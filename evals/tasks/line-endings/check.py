from pathlib import Path

expected = (
    b"; server settings\r\n[server]\r\n\thost = 0.0.0.0\r\n\tport = 8080\r\n\r\n"
    b"[request]\r\n\ttimeout = 45\r\n\tretries = 3\r\n\r\n[idle]\r\n\ttimeout = 30\r\n"
)
assert Path("config/server.ini").read_bytes() == expected
