"""Отдаёт только папку lan_share/ по локальной сети. Репозиторий не публикует."""

from __future__ import annotations

import html
import io
import json
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARE = ROOT / "lan_share"
PORT = 8765
FIREWALL_RULE = f"youtobe-maker lan_share {PORT}"
_READ_TIMEOUT = 15


class ShareHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SHARE), **kwargs)

    def translate_path(self, path: str) -> str:
        translated = Path(super().translate_path(path))
        root = SHARE.resolve()
        try:
            resolved = translated.resolve()
        except OSError:
            return str(root)
        if resolved != root and root not in resolved.parents:
            return str(root)
        return str(resolved)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parts.query)
        if "resume" in query and "total" in query:
            self._send_resume_status(query)
            return
        if _is_partial_name(Path(self.translate_path(parts.path)).name):
            self.send_error(404, "File not found")
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        target = Path(self.translate_path(urllib.parse.urlsplit(self.path).path))
        if _is_partial_name(target.name):
            self.send_error(404, "File not found")
            return
        super().do_HEAD()

    def list_directory(self, path):
        folder = Path(path)
        try:
            entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError:
            self.send_error(404, "No permission to list directory")
            return None
        rows: list[str] = []
        for entry in entries:
            if _is_partial_name(entry.name):
                continue
            href = urllib.parse.quote(entry.name)
            label = entry.name + ("/" if entry.is_dir() else "")
            if entry.is_dir():
                href += "/"
            rows.append(f'<li><a href="{html.escape(href, quote=True)}">{html.escape(label)}</a></li>')
        listing = "\n".join(rows) if rows else "<li>Папка пустая</li>"
        page = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>lan_share</title>
<style>
body { font-family: sans-serif; max-width: 42rem; margin: 1.25rem; line-height: 1.45; }
button { margin-left: 0.5rem; }
progress { width: 100%; height: 1.4rem; }
#progress { margin: 0.75rem 0 1rem; }
#status { margin: 0.4rem 0 0; word-break: break-word; }
.hint { color: #333; }
.pending { background: #fff6e8; padding: 0.75rem 1rem; margin: 1rem 0; }
.hidden { display: none; }
</style>
</head>
<body>
<h1>lan_share</h1>
<form id="upload" method="post" enctype="multipart/form-data">
<p><input id="file" type="file" name="file" multiple>
<button type="submit">Загрузить</button></p>
</form>
<p class="hint">Если связь оборвётся, уже записанная часть останется здесь. Выбери тот же файл ещё раз и нажми «Загрузить» — отправится только остаток.</p>
__PENDING__
<div id="progress" class="hidden">
<progress id="bar" max="100" value="0"></progress>
<p id="status"></p>
<p><button type="button" id="resume" class="hidden">Продолжить загрузку</button></p>
</div>
<h2>Файлы</h2>
<ul>
__LISTING__
</ul>
<script>
(function () {
  var form = document.getElementById("upload");
  var box = document.getElementById("progress");
  var bar = document.getElementById("bar");
  var status = document.getElementById("status");
  var button = form.querySelector("button");
  var input = document.getElementById("file");
  var resumeBtn = document.getElementById("resume");
  var queue = [];
  var busy = false;

  form.addEventListener("submit", function (event) {
    if (!window.XMLHttpRequest || !window.File) return;
    event.preventDefault();
    queue = filesFromInput();
    if (!queue.length) {
      show("Выбери файл");
      return;
    }
    if (resumeBtn) resumeBtn.classList.add("hidden");
    show(queue[0].name + " — проверяю, сколько уже записано на компьютере…");
    runQueue();
  });

  if (resumeBtn) {
    resumeBtn.addEventListener("click", function () {
      if (!queue.length) queue = filesFromInput();
      if (!queue.length) {
        show("Браузер уже забыл файл. Выбери тот же файл ещё раз и нажми «Загрузить». Записанная часть на компьютере сохранилась.");
        return;
      }
      resumeBtn.classList.add("hidden");
      busy = false;
      show(queue[0].name + " — продолжаю загрузку…");
      runQueue();
    });
  }

  function filesFromInput() {
    var picked = [];
    if (!input.files) return picked;
    var i;
    for (i = 0; i < input.files.length; i++) picked.push(input.files[i]);
    return picked;
  }

  function runQueue() {
    if (busy || !queue.length) return;
    busy = true;
    button.disabled = true;
    sendNext(0, 0);
  }

  function sendNext(tries, savedAt) {
    var file = queue[0];
    var label = file.name;
    if (queue.length > 1) label += " · ещё " + (queue.length - 1);
    askOffset(file).then(function (offset) {
      savedAt = offset;
      if (offset > 0 && offset < file.size) {
        show(label + " — на компьютере уже " + formatBytes(offset) + " из " + formatBytes(file.size) + ", дописываю остаток");
      } else if (file.size > 0 && offset >= file.size) {
        show(label + " — файл уже записан целиком, завершаю");
      } else {
        show(label + " — записанного куска нет, отправляю с начала");
      }
      return postSlice(file, offset, label, 0);
    }).then(function (result) {
      if (!result.done) throw new Error("сервер принял не весь остаток");
      queue.shift();
      if (queue.length) {
        sendNext(0, 0);
        return;
      }
      busy = false;
      button.disabled = false;
      bar.value = 100;
      show(file.name + " — готово, обновляю список");
      location.reload();
    }).catch(function (err) {
      var reason = (err && err.message) ? err.message : "нет связи";
      var kept = savedAt > 0 ? (" На компьютере уже есть " + formatBytes(savedAt) + ".") : " На компьютере пока ничего не сохранилось.";
      if (tries < 2 && (reason === "нет связи" || reason === "не удалось узнать сохранённый размер")) {
        show(label + " — " + reason + ", пробую ещё раз." + kept);
        window.setTimeout(function () { sendNext(tries + 1, savedAt); }, 1000);
        return;
      }
      busy = false;
      button.disabled = false;
      if (resumeBtn) resumeBtn.classList.remove("hidden");
      show(label + " — не удалось дописать: " + reason + "." + kept + " Нажми «Продолжить загрузку». Если обновишь страницу, выбери тот же файл ещё раз: он будет в блоке «Незаконченные загрузки».");
    });
  }

  function askOffset(file) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      var path = location.pathname || "/";
      xhr.open("GET", path + "?resume=" + encodeURIComponent(file.name) + "&total=" + file.size);
      xhr.onload = function () {
        if (xhr.status !== 200) {
          reject(new Error("сервер не сказал, сколько уже записано"));
          return;
        }
        try {
          var payload = JSON.parse(xhr.responseText);
          resolve(payload.offset || 0);
        } catch (e) {
          reject(new Error("не удалось узнать сохранённый размер"));
        }
      };
      xhr.onerror = function () { reject(new Error("нет связи")); };
      xhr.send();
    });
  }

  function postSlice(file, offset, label, hops) {
    if (offset > file.size) offset = file.size;
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      var started = Date.now();
      paint(label, offset, file.size, started, offset);
      xhr.open("POST", location.pathname || "/");
      xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
      xhr.setRequestHeader("X-Upload-Offset", String(offset));
      xhr.setRequestHeader("X-Upload-Total", String(file.size));
      xhr.upload.onprogress = function (e) {
        paint(label, offset + (e.loaded || 0), file.size, started, offset);
      };
      xhr.onload = function () {
        var payload = {};
        try { payload = JSON.parse(xhr.responseText || "{}"); } catch (e) { payload = {}; }
        if (xhr.status === 409) {
          resolve({done: false, offset: payload.offset || 0, retry: true});
          return;
        }
        if (xhr.status >= 200 && xhr.status < 300 && payload.done) {
          resolve({done: true});
          return;
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve({done: false, offset: payload.offset || offset, retry: true});
          return;
        }
        reject(new Error(payload.error || ("сервер ответил " + xhr.status)));
      };
      xhr.onerror = function () { reject(new Error("нет связи")); };
      xhr.onabort = function () { reject(new Error("загрузка отменена")); };
      xhr.send(file.slice(offset));
    }).then(function (result) {
      if (!result.retry) return result;
      if (result.offset === offset || hops >= 8) throw new Error("сервер не сдвинул место продолжения");
      return postSlice(file, result.offset, label, hops + 1);
    });
  }

  function paint(label, done, total, started, base) {
    var pct = total ? Math.min(100, Math.round(done * 100 / total)) : 0;
    bar.value = pct;
    if (total && done >= total) {
      show(label + " — 100% · записываю на диск…");
      return;
    }
    var elapsed = (Date.now() - started) / 1000;
    var speed = elapsed > 0.2 ? Math.max(0, done - base) / elapsed : 0;
    var left = speed > 0 ? (total - done) / speed : 0;
    var line = label + " — " + pct + "% · " + formatBytes(done) + " / " + formatBytes(total);
    if (speed > 0) line += " · " + formatBytes(speed) + "/с";
    if (left > 0) line += " · ещё " + formatTime(left);
    show(line);
  }

  function show(text) {
    box.classList.remove("hidden");
    status.textContent = text;
  }

  function formatBytes(n) {
    if (n < 1024) return Math.round(n) + " Б";
    if (n < 1048576) return (n / 1024).toFixed(1) + " КБ";
    if (n < 1073741824) return (n / 1048576).toFixed(1) + " МБ";
    return (n / 1073741824).toFixed(2) + " ГБ";
  }

  function formatTime(sec) {
    sec = Math.max(0, Math.round(sec));
    var m = Math.floor(sec / 60);
    var s = sec % 60;
    if (m >= 60) {
      var h = Math.floor(m / 60);
      m = m % 60;
      return h + " ч " + m + " мин";
    }
    if (m > 0) return m + " мин " + s + " с";
    return s + " с";
  }
})();
</script>
</body>
</html>
"""
        body = page.replace("__LISTING__", listing, 1).replace("__PENDING__", _pending_html(folder), 1)
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return io.BytesIO(encoded)

    def do_POST(self) -> None:
        if self.headers.get("X-Upload-Offset") is not None:
            self._resume_upload()
            return
        try:
            self._save_uploads()
        except (ConnectionError, TimeoutError):
            _console_status(
                f"Загрузка {self.client_address[0]}: соединение оборвалось",
                newline=True,
            )
            return
        except (OSError, ValueError) as exc:
            _console_status(
                f"Загрузка {self.client_address[0]}: ошибка — {exc}",
                newline=True,
            )
            self.send_error(400, explain=str(exc))
            return
        location = urllib.parse.urlsplit(self.path).path or "/"
        if not location.endswith("/"):
            location += "/"
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _upload_dir(self) -> Path:
        raw = urllib.parse.urlsplit(self.path).path or "/"
        folder = Path(self.translate_path(raw))
        if folder.is_file():
            folder = folder.parent
        root = SHARE.resolve()
        try:
            folder = folder.resolve()
        except OSError:
            return root
        if not folder.is_dir() or (folder != root and root not in folder.parents):
            return root
        return folder

    def _save_uploads(self) -> int:
        header = self.headers.get("Content-Type", "")
        match = re.search(r'boundary="?([^";]+)"?', header)
        if not match or "multipart/form-data" not in header:
            raise ValueError("нужна форма с файлом")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("нет длины запроса") from exc
        if length <= 0:
            raise ValueError("пустой запрос")
        boundary = match.group(1).encode("ascii", "replace")
        client = self.client_address[0]
        label = {"name": "приём данных"}
        reader = _BodyReader(
            self.rfile,
            length,
            on_progress=lambda done, total: _emit_upload_progress(client, label["name"], done, total),
        )
        reader.tick(force=True)
        if not _stream_until(reader, b"--" + boundary, None):
            raise ValueError("повреждённая загрузка")
        saved = 0
        dest_dir = self._upload_dir()
        while True:
            peek = reader.read(2)
            if peek.startswith(b"--") or not peek:
                break
            if peek != b"\r\n":
                reader.push_back(peek)
            headers = _read_part_headers(reader)
            filename = _filename_from_disposition(headers)
            end = b"\r\n--" + boundary
            if not filename:
                if not _stream_until(reader, end, None):
                    break
                continue
            label["name"] = filename
            reader.tick(force=True)
            target = _unique_path(dest_dir, filename)
            if SHARE.resolve() not in target.resolve().parents:
                raise ValueError("файл вне папки")
            try:
                with target.open("wb") as handle:
                    complete = _stream_until(reader, end, handle)
                if not complete:
                    raise ValueError("загрузка оборвалась")
            except Exception:
                target.unlink(missing_ok=True)
                raise
            saved += 1
            _console_status(
                f"Загрузка {client}: {target.name} — сохранён, {_fmt_size(target.stat().st_size)}",
                newline=True,
            )
        if saved == 0:
            _console_status(f"Загрузка {client}: файл не выбран", newline=True)
        return saved

    def _send_resume_status(self, query: dict[str, list[str]]) -> None:
        try:
            name = _safe_filename(urllib.parse.unquote(query["resume"][0]))
            total = int(query["total"][0])
        except (KeyError, ValueError, IndexError):
            self._send_json(400, {"offset": 0, "error": "некорректный запрос"})
            return
        if name is None or total < 0:
            self._send_json(400, {"offset": 0, "error": "некорректное имя или размер"})
            return
        part, meta = _partial_paths(self._upload_dir(), name)
        offset = _partial_offset(part, meta, total)
        self._send_json(200, {"offset": offset})

    def _resume_upload(self) -> None:
        self.close_connection = True
        try:
            self._resume_upload_body()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (OSError, ValueError) as exc:
            _console_status(
                f"Загрузка {self.client_address[0]}: ошибка — {exc}",
                newline=True,
            )
            self._send_json(400, {"done": False, "error": str(exc)})

    def _resume_upload_body(self) -> None:
        name = _safe_filename(urllib.parse.unquote(self.headers.get("X-File-Name", "")))
        if name is None:
            raise ValueError("некорректное имя файла")
        try:
            offset = int(self.headers.get("X-Upload-Offset", ""))
            total = int(self.headers.get("X-Upload-Total", ""))
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("некорректный размер загрузки") from exc
        if offset < 0 or total < 0 or length < 0 or offset > total or length > total - offset:
            raise ValueError("размер куска не сходится")
        if offset < total and length == 0:
            raise ValueError("пустой кусок")
        client = self.client_address[0]
        directory = self._upload_dir()
        part, meta = _partial_paths(directory, name)
        with _part_lock(part):
            actual = _partial_offset(part, meta, total)
            if offset != actual:
                self._send_json(409, {"done": False, "offset": actual})
                return
            if offset == total:
                final = _finalize_partial(directory, name, part, meta)
                _console_status(
                    f"Загрузка {client}: {final.name} — сохранён, {_fmt_size(final.stat().st_size)}",
                    newline=True,
                )
                self._send_json(200, {"done": True, "name": final.name, "offset": total})
                return
            if offset == 0:
                part.write_bytes(b"")
                meta.write_text(str(total), encoding="ascii")
                _console_status(f"Загрузка {client}: {name} — 0% · 0 Б / {_fmt_size(total)}", newline=False)
            else:
                _console_status(
                    f"Загрузка {client}: {name} — продолжение с {_fmt_size(offset)} из {_fmt_size(total)}",
                    newline=True,
                )
            received = offset
            last_tick = 0.0
            left = length
            try:
                self.connection.settimeout(_READ_TIMEOUT)
            except OSError:
                pass
            try:
                with part.open("ab") as handle:
                    while left > 0:
                        try:
                            chunk = self.rfile.read(min(left, _CHUNK))
                        except TimeoutError:
                            break
                        if not chunk:
                            break
                        handle.write(chunk)
                        handle.flush()
                        left -= len(chunk)
                        received += len(chunk)
                        now = time.monotonic()
                        if left == 0 or now - last_tick >= 0.3:
                            last_tick = now
                            _emit_upload_progress(client, name, received, total)
            except (ConnectionError, TimeoutError):
                stored = part.stat().st_size if part.exists() else received
                _console_status(
                    f"Загрузка {client}: {name} — оборвалась на {_fmt_size(stored)} из {_fmt_size(total)}, можно продолжить",
                    newline=True,
                )
                return
            finally:
                try:
                    self.connection.settimeout(None)
                except OSError:
                    pass
            stored = part.stat().st_size if part.exists() else 0
            if stored == total:
                final = _finalize_partial(directory, name, part, meta)
                _console_status(
                    f"Загрузка {client}: {final.name} — сохранён, {_fmt_size(final.stat().st_size)}",
                    newline=True,
                )
                self._send_json(200, {"done": True, "name": final.name, "offset": total})
                return
            if left > 0:
                _console_status(
                    f"Загрузка {client}: {name} — оборвалась на {_fmt_size(stored)} из {_fmt_size(total)}, можно продолжить",
                    newline=True,
                )
            self._send_json(200, {"done": False, "offset": stored})

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            self.close_connection = True


_CHUNK = 1024 * 256
_STATUS_LOCK = threading.Lock()
_status_width = 0
_PART_LOCKS: dict[str, threading.Lock] = {}
_PART_LOCKS_GUARD = threading.Lock()
_WIN_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class _BodyReader:
    def __init__(self, source, remaining: int, on_progress=None) -> None:
        self.source = source
        self.remaining = remaining
        self.total = remaining
        self.buf = b""
        self.on_progress = on_progress
        self._last_tick = 0.0

    def read(self, size: int) -> bytes:
        chunks: list[bytes] = []
        need = size
        if self.buf:
            take, self.buf = self.buf[:need], self.buf[need:]
            chunks.append(take)
            need -= len(take)
        progressed = False
        while need > 0 and self.remaining > 0:
            chunk = self.source.read(min(need, self.remaining, _CHUNK))
            if not chunk:
                break
            self.remaining -= len(chunk)
            chunks.append(chunk)
            need -= len(chunk)
            progressed = True
        if progressed:
            self._tick(force=self.remaining == 0)
        return b"".join(chunks)

    def push_back(self, data: bytes) -> None:
        self.buf = data + self.buf

    def tick(self, force: bool = False) -> None:
        self._tick(force=force)

    def _tick(self, force: bool = False) -> None:
        if self.on_progress is None or self.total <= 0:
            return
        now = time.monotonic()
        done = self.total - self.remaining
        if not force and done < self.total and now - self._last_tick < 0.3:
            return
        self._last_tick = now
        self.on_progress(done, self.total)


def _fmt_size(n: int) -> str:
    size = max(0, int(n))
    if size < 1024:
        return f"{size} Б"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} КБ"
    if size < 1024**3:
        return f"{size / 1024**2:.1f} МБ"
    return f"{size / 1024**3:.2f} ГБ"


def _short_name(name: str, limit: int = 60) -> str:
    if len(name) <= limit:
        return name
    return name[: limit - 1] + "…"


def _console_status(text: str, *, newline: bool) -> None:
    global _status_width
    try:
        with _STATUS_LOCK:
            width = max(_status_width, len(text))
            sys.stdout.write("\r" + text + (" " * (width - len(text))))
            if newline:
                sys.stdout.write("\n")
                _status_width = 0
            else:
                _status_width = width
            sys.stdout.flush()
    except OSError:
        return


def _is_partial_name(name: str) -> bool:
    return name.endswith(".part") or name.endswith(".partmeta")


def _pending_html(folder: Path) -> str:
    items: list[str] = []
    try:
        metas = sorted(folder.glob("*.partmeta"), key=lambda item: item.name.lower())
    except OSError:
        return ""
    for meta in metas:
        name = meta.name[: -len(".partmeta")]
        part = folder / f"{name}.part"
        if not name or not part.is_file():
            continue
        try:
            total = int(meta.read_text(encoding="ascii").strip())
            size = part.stat().st_size
        except (OSError, ValueError):
            continue
        if size <= 0 or total <= 0:
            continue
        items.append(
            "<li><b>"
            + html.escape(name)
            + "</b> — записано "
            + html.escape(_fmt_size(size))
            + " из "
            + html.escape(_fmt_size(total))
            + ". Чтобы продолжить, выбери этот же файл и нажми «Загрузить».</li>"
        )
    if not items:
        return ""
    return (
        '<section class="pending"><h2>Незаконченные загрузки</h2><ul>'
        + "".join(items)
        + "</ul></section>"
    )


def _part_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _PART_LOCKS_GUARD:
        lock = _PART_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PART_LOCKS[key] = lock
        return lock


def _partial_paths(directory: Path, name: str) -> tuple[Path, Path]:
    part = directory / f"{name}.part"
    meta = directory / f"{name}.partmeta"
    root = SHARE.resolve()
    parent = part.parent.resolve()
    if parent != root and root not in parent.parents:
        raise ValueError("файл вне папки")
    return part, meta


def _partial_offset(part: Path, meta: Path, total: int) -> int:
    if total < 0:
        raise ValueError("некорректный размер")
    if not part.exists():
        meta.unlink(missing_ok=True)
        return 0
    try:
        saved_total = int(meta.read_text(encoding="ascii").strip())
        size = part.stat().st_size
    except (OSError, ValueError):
        part.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        return 0
    if saved_total != total or size > total:
        part.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        return 0
    return size


def _finalize_partial(directory: Path, name: str, part: Path, meta: Path) -> Path:
    final = _unique_path(directory, name)
    if part.exists():
        part.replace(final)
    else:
        final.write_bytes(b"")
    meta.unlink(missing_ok=True)
    return final


def _emit_upload_progress(client: str, name: str, done: int, total: int) -> None:
    pct = min(100, done * 100 // total) if total else 0
    _console_status(
        f"Загрузка {client}: {_short_name(name)} — {pct}% · {_fmt_size(done)} / {_fmt_size(total)}",
        newline=False,
    )


def _stream_until(reader: _BodyReader, token: bytes, dest) -> bool:
    window = b""
    keep = max(len(token) - 1, 0)
    while True:
        chunk = reader.read(_CHUNK)
        if not chunk and not window:
            return False
        window += chunk
        found = window.find(token)
        if found != -1:
            if dest is not None:
                dest.write(window[:found])
            reader.push_back(window[found + len(token) :])
            return True
        if not chunk:
            return False
        if len(window) > keep:
            if dest is not None:
                dest.write(window[:-keep])
            window = window[-keep:]


def _read_part_headers(reader: _BodyReader) -> bytes:
    blob = bytearray()
    while b"\r\n\r\n" not in blob:
        chunk = reader.read(512)
        if not chunk:
            break
        blob += chunk
        if len(blob) > 16384:
            break
    raw, sep, rest = bytes(blob).partition(b"\r\n\r\n")
    if sep:
        reader.push_back(rest)
    return raw


def _safe_filename(raw: str) -> str | None:
    name = Path(raw.replace("\\", "/")).name.strip().rstrip(". ")
    if not name or name in {".", ".."} or _WIN_BAD.search(name):
        return None
    if name.split(".", 1)[0].upper() in _RESERVED:
        return None
    if len(name) > 180:
        return None
    return name


def _filename_from_disposition(headers: bytes) -> str | None:
    text = headers.decode("utf-8", "replace")
    starred = re.search(r"filename\*\s*=\s*UTF-8''([^;\r\n]+)", text, re.IGNORECASE)
    if starred:
        return _safe_filename(urllib.parse.unquote(starred.group(1)))
    quoted = re.search(r'filename\s*=\s*"([^"]*)"', text, re.IGNORECASE)
    if quoted:
        return _safe_filename(quoted.group(1))
    plain = re.search(r"filename\s*=\s*([^;\r\n]+)", text, re.IGNORECASE)
    if plain:
        return _safe_filename(plain.group(1).strip())
    return None


def _unique_path(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem = Path(name).stem
    suffix = Path(name).suffix
    for number in range(2, 1000):
        candidate = directory / f"{stem} ({number}){suffix}"
        if not candidate.exists():
            return candidate
    raise OSError("слишком много файлов с таким именем")


_VIRTUAL_IFACE = re.compile(
    r"tun|tap|vpn|nekoray|wintun|wireguard|wsl|hyper-v|vethernet|virtual|loopback|bluetooth|docker",
    re.IGNORECASE,
)


def _from_windows() -> list[tuple[str, str]]:
    script = (
        "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | "
        "ForEach-Object { '{0}|{1}' -f $_.IPAddress, $_.InterfaceAlias }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        if "|" not in line:
            continue
        ip, alias = line.split("|", 1)
        ip, alias = ip.strip(), alias.strip()
        if ip:
            rows.append((ip, alias))
    return rows


def lan_ipv4() -> list[str]:
    """Адреса, которые откроются с телефона в той же Wi-Fi. VPN и link-local не берём."""
    rows = _from_windows() if sys.platform == "win32" else []
    physical = [ip for ip, alias in rows if not _VIRTUAL_IFACE.search(alias)]
    if physical:
        return physical
    fallback = [ip for ip, _alias in rows]
    if fallback:
        return fallback
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.168.0.1", 80))
        ip = probe.getsockname()[0]
        probe.close()
    except OSError:
        return []
    if ip.startswith("127.") or ip.startswith("169.254."):
        return []
    return [ip]


def _firewall_show() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"],
        capture_output=True,
        text=True,
        timeout=15,
    )


def rule_exists() -> bool:
    try:
        return _firewall_show().returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_firewall(port: int) -> None:
    """Wi-Fi часто в профиле Public: без правила телефон видит адрес, но соединение режет брандмауэр."""
    if sys.platform != "win32":
        return
    if rule_exists():
        print(f"Firewall: вход TCP {port} уже разрешён.", flush=True)
        return
    cmd = [
        "netsh",
        "advfirewall",
        "firewall",
        "add",
        "rule",
        f"name={FIREWALL_RULE}",
        "dir=in",
        "action=allow",
        "protocol=TCP",
        f"localport={port}",
        "profile=any",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Firewall: не удалось добавить правило ({exc})", flush=True)
        return
    text = f"{result.stdout}\n{result.stderr}".lower()
    if result.returncode == 0 or "already exists" in text or "уже существует" in text:
        print(f"Firewall: вход TCP {port} разрешён.", flush=True)
        return
    if "requires elevation" not in text and "требует повышения" not in text:
        print(f"Firewall: {result.stdout.strip() or result.stderr.strip()}", flush=True)
        return
    print("Firewall: нужно подтвердить запрос Windows, иначе другие устройства не подключатся.", flush=True)
    params = (
        "advfirewall firewall add rule "
        f'name="{FIREWALL_RULE}" dir=in action=allow protocol=TCP localport={port} profile=any'
    )
    launched = ctypes_shell_runas("netsh", params)
    if launched <= 32:
        print("Firewall: запрос прав отменён. С телефона папка не откроется.", flush=True)
        return
    for _ in range(60):
        time.sleep(1)
        if rule_exists():
            print(f"Firewall: вход TCP {port} разрешён.", flush=True)
            return
    print("Firewall: правило не появилось. Подтверди запрос прав и запусти SHARE_LAN.bat ещё раз.", flush=True)


def ctypes_shell_runas(exe: str, params: str) -> int:
    import ctypes

    return int(ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1))


def main() -> None:
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except (AttributeError, OSError):
        pass
    SHARE.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer.allow_reuse_address = True
    try:
        server = ThreadingHTTPServer(("0.0.0.0", PORT), ShareHandler)
    except OSError as exc:
        print(f"Порт {PORT} занят или недоступен: {exc}", flush=True)
        raise SystemExit(1) from exc

    print(f"Папка: {SHARE}", flush=True)
    print("В git эта папка не попадает. Открыт только её каталог, не весь проект.", flush=True)
    print(f"Этот компьютер: http://127.0.0.1:{PORT}/", flush=True)
    ips = lan_ipv4()
    if not ips:
        print("Адрес в локальной сети не найден. Проверь Wi-Fi или кабель.", flush=True)
    for ip in ips:
        print(f"Другие устройства: http://{ip}:{PORT}/", flush=True)
    threading.Thread(target=ensure_firewall, args=(PORT,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
