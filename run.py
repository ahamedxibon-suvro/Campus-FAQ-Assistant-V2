"""Start the campus application locally or behind an HTTPS reverse proxy."""
import os
from waitress import serve
from app import app

if __name__ == "__main__":
    host = os.getenv("CAMPUS_HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    print(f"Campus FAQ is listening on http://{host}:{port}", flush=True)
    serve(app, host=host, port=port, max_request_body_size=32 * 1024 * 1024)
