"""Interface text in English and Indonesian. The model answers in whatever language you use."""

from __future__ import annotations

from collections.abc import Mapping

EN = {
    "ask_edit": "Apply this edit?",
    "ask_run": "Run this command?",
    "ask_mcp": "Call this tool?",
    "choices": "[y]es  [a]lways  [n]o, or say what to do instead",
    "choices_once": "[y]es  [n]o, or say what to do instead",
    "risk": "careful: this {risk}",
    "denied": "not run",
    "passed": "passed",
    "failed": "failed",
    "thinking": "thinking",
    "writing": "writing",
    "running": "running",
    "checking": "checking",
    "retry": "{text}. Trying again in {wait:.0f}s.",
    "compact": "Compacting the conversation ({text}).",
    "more_lines": "… {count} more lines",
    "summary": "{steps} steps · {input} tokens in, {cached}% from cache · {output} out",
    "interrupted": "Interrupted. Tell tupai how to go on, or start something else.",
    "unverified": "The check still fails after {rounds} tries: {command}",
    "undone": "Took back: {files}",
    "undo_skipped": "Left alone, because it changed since: {files}",
    "undo_nothing": "Nothing to undo in this session.",
    "trust": "This project wants to run `{command}` after every edit. Allow it here?",
    "trust_skipped": "Not running the project's own check `{command}`. Pass --verify to use it.",
    "welcome": "{model} on {provider} · mode {mode} · /help for commands",
    "mode": "Mode: {mode}",
    "bye": "Continue later with: tupai --continue",
    "unknown_command": "No such command. Try /help.",
    "new_session": "New session.",
    "model_kept": "Model: {model}",
    "error": "Error",
    "demo_start": "The model is a script. The tools, the prompt and the check are real.",
    "demo_end": "For a real model: export {key}=... and run `tupai` in your project.",
}

ID = {
    "ask_edit": "Terapkan perubahan ini?",
    "ask_run": "Jalankan perintah ini?",
    "ask_mcp": "Panggil tool ini?",
    "choices": "[y]a  [s]elalu  [t]idak, atau tulis maunya bagaimana",
    "choices_once": "[y]a  [t]idak, atau tulis maunya bagaimana",
    "risk": "hati-hati: perintah ini {risk}",
    "denied": "tidak dijalankan",
    "passed": "lolos",
    "failed": "gagal",
    "thinking": "berpikir",
    "writing": "menulis",
    "running": "berjalan",
    "checking": "memeriksa",
    "retry": "{text}. Dicoba lagi dalam {wait:.0f} detik.",
    "compact": "Meringkas percakapan ({text}).",
    "more_lines": "… {count} baris lagi",
    "summary": "{steps} langkah · {input} token masuk, {cached}% dari cache · {output} keluar",
    "interrupted": "Dihentikan. Beri tahu tupai kelanjutannya, atau mulai yang lain.",
    "unverified": "Pemeriksaan masih gagal setelah {rounds} kali: {command}",
    "undone": "Dibatalkan: {files}",
    "undo_skipped": "Dibiarkan, karena sudah berubah lagi: {files}",
    "undo_nothing": "Tidak ada yang bisa dibatalkan di sesi ini.",
    "trust": "Proyek ini ingin menjalankan `{command}` setiap selesai mengedit. Izinkan di sini?",
    "trust_skipped": "Pemeriksaan bawaan proyek `{command}` dilewati. Pakai --verify untuk itu.",
    "welcome": "{model} di {provider} · mode {mode} · /help untuk daftar perintah",
    "mode": "Mode: {mode}",
    "bye": "Lanjutkan nanti dengan: tupai --continue",
    "unknown_command": "Perintah itu tidak ada. Coba /help.",
    "new_session": "Sesi baru.",
    "model_kept": "Model: {model}",
    "error": "Galat",
    "demo_start": "Modelnya hanya skrip. Tool, izin, dan pemeriksaannya sungguhan.",
    "demo_end": "Untuk model sungguhan: export {key}=... lalu jalankan `tupai` di proyekmu.",
}

# The reasons from policy.py, which are written to follow "this …".
RISKS_ID = {
    "publishes commits": "menerbitkan commit",
    "deletes untracked files": "menghapus file yang belum dilacak git",
    "can discard changes": "bisa membuang perubahan",
    "discards changes": "membuang perubahan",
    "rewrites history": "menulis ulang riwayat git",
    "runs as root": "berjalan sebagai root",
    "runs as another user": "berjalan sebagai pengguna lain",
    "writes raw devices": "menulis langsung ke perangkat",
    "formats a disk": "memformat disk",
    "powers off the machine": "mematikan mesin",
    "restarts the machine": "menyalakan ulang mesin",
    "schedules commands": "menjadwalkan perintah",
    "reaches another machine": "masuk ke mesin lain",
    "copies to another machine": "menyalin ke mesin lain",
    "can copy to another machine": "bisa menyalin ke mesin lain",
    "opens a raw connection": "membuka koneksi mentah",
    "changes infrastructure": "mengubah infrastruktur",
    "changes a cluster": "mengubah cluster",
    "is a fork bomb": "adalah fork bomb",
    "runs whatever is piped into it": "menjalankan apa pun yang dialirkan ke dalamnya",
    "writes outside the workspace": "menulis di luar folder proyek",
    "could not be parsed": "tidak bisa dibaca dengan pasti",
    "touches a file that usually holds credentials": "menyentuh file yang biasa berisi kredensial",
    "runs text as a command": "menjalankan teks sebagai perintah",
    "deletes a whole folder": "menghapus satu folder penuh",
    "sends data to another machine": "mengirim data ke mesin lain",
    "changes every file it finds": "mengubah semua file yang ditemukannya",
    "changes permissions recursively": "mengubah izin secara rekursif",
    "publishes outside this machine": "menerbitkan ke luar mesin ini",
}

LANGUAGES = {"en": EN, "id": ID}


class Text:
    def __init__(self, language: str = "en") -> None:
        self.language = language if language in LANGUAGES else "en"
        self._table = LANGUAGES[self.language]

    def __call__(self, key: str, /, **values: object) -> str:
        return self._table[key].format(**values)

    def risk(self, reason: str) -> str:
        translated = RISKS_ID.get(reason, reason) if self.language == "id" else reason
        return self("risk", risk=translated)


def detect(env: Mapping[str, str]) -> str:
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if value := env.get(name):
            return "id" if value.lower().startswith(("id_", "id.")) or value == "id" else "en"
    return "en"
