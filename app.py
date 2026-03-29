"""
app.py - Thermomix Recept App
"""

import base64
import io
import json
import os
import re
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler

API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
MAX_GROOTTE = 20 * 1024 * 1024

SYSTEEM_PROMPT = """
Je bent een professionele Thermomix-receptontwikkelaar. Je krijgt een foto van een recept.

BELANGRIJKE REGELS:
1. Lees de tekst op de foto HEEL ZORGVULDIG. Corrigeer eventuele scan-fouten (bv. "mussen" moet "intussen" zijn).
2. Schrijf ALTIJD in correct Nederlands.
3. ELKE stap MOET Thermomix-instellingen bevatten. Geen enkele stap mag tijd, temperatuur én snelheid allemaal leeg laten.
4. Gebruik deze Thermomix-richtlijnen:
   - Hakken/raspen: snelheid 5-7, 5-10 sec, geen temperatuur
   - Mengen/roeren: snelheid 3-4, 10-30 sec, geen temperatuur
   - Fruiten/bakken: snelheid 1, 120°C (Varoma), 3-8 min
   - Koken/sudderen: snelheid 1-2, 90-100°C, 5-30 min
   - Stomen: snelheid 2, Varoma (120°C), 15-30 min
   - Pureren/mixen: snelheid 7-10, 30-60 sec, geen temperatuur
   - Kneden: snelheid kneden (vermeld als "kneden"), 2-3 min
   - Afkoelen/rusten: zet temperatuur en snelheid op null, geef wel de rusttijd aan
5. Geef ALLEEN een JSON object terug, geen uitleg of markdown.

JSON formaat:
{
  "titel": "Naam van het gerecht",
  "porties": "4 personen",
  "bereidingstijd": "30 minuten",
  "ingredienten": ["200g bloem", "3 eieren"],
  "stappen": [
    {
      "nummer": 1,
      "instructie": "Doe de ui en knoflook in de mengkom en hak fijn.",
      "tijd": "5 seconden",
      "temperatuur": null,
      "snelheid": "7"
    },
    {
      "nummer": 2,
      "instructie": "Voeg olijfolie toe en fruit de ui.",
      "tijd": "3 minuten",
      "temperatuur": "120°C",
      "snelheid": "1"
    },
    {
      "nummer": 3,
      "instructie": "Meng de saus goed door.",
      "tijd": "20 seconden",
      "temperatuur": null,
      "snelheid": "4"
    }
  ],
  "tips": "Serveer direct na bereiding."
}
""".strip()


def verklein_foto(foto_base64, mime_type):
    foto_bytes = base64.b64decode(foto_base64)
    if len(foto_bytes) <= 1024 * 1024:
        return foto_base64, mime_type
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(foto_bytes))
        max_dim = 1600
        w, h = img.size
        if w > max_dim or h > max_dim:
            r = min(max_dim/w, max_dim/h)
            img = img.resize((int(w*r), int(h*r)), Image.LANCZOS)
        buf = io.BytesIO()
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=85)
        buf.seek(0)
        data = buf.read()
        print(f"[Foto] Verkleind: {len(foto_bytes)//1024}KB -> {len(data)//1024}KB")
        return base64.b64encode(data).decode(), "image/jpeg"
    except ImportError:
        return foto_base64, mime_type


def foto_naar_recept(foto_base64, mime_type):
    if not API_KEY:
        raise ValueError("ANTHROPIC_API_KEY niet ingesteld.")
    foto_base64, mime_type = verklein_foto(foto_base64, mime_type)
    print(f"[API] Versturen naar Claude ({len(foto_base64)//1024}KB)...")
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={
            "model": "claude-sonnet-4-20250514",
            "max_tokens": 2000,
            "system": SYSTEEM_PROMPT,
            "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": foto_base64}},
                {"type": "text", "text": "Analyseer dit recept en geef Thermomix-instructies in het Nederlands."}
            ]}]
        },
        timeout=90,
    )
    if not r.ok:
        fout_detail = ""
        try:
            fout_detail = r.json().get("error", {}).get("message", r.text[:200])
        except Exception:
            fout_detail = r.text[:200]
        raise ValueError(f"Claude API fout {r.status_code}: {fout_detail}")
    tekst = r.json()["content"][0]["text"]
    tekst = re.sub(r"```(?:json)?\s*", "", tekst).strip().rstrip("`").strip()
    return json.loads(tekst)


HTML = open(os.path.join(os.path.dirname(__file__), "index.html"), encoding="utf-8").read()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        if self.command == "POST":
            print(f"[Server] {self.command} {self.path}")

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(HTML.encode("utf-8"))

    def do_POST(self):
        if self.path == "/analyseer":
            try:
                lengte = int(self.headers.get("Content-Length", 0))
                if lengte > MAX_GROOTTE:
                    return self._fout(f"Foto te groot ({lengte//1024//1024}MB). Max is 20MB.")
                body = json.loads(self.rfile.read(lengte))
                recept = foto_naar_recept(body["foto"], body["mime_type"])
                self._ok(json.dumps(recept, ensure_ascii=False).encode("utf-8"))
                print(f"[Server] '{recept.get('titel','?')}' verwerkt ✓")
            except Exception as e:
                print(f"[Fout] {e}")
                self._fout(str(e))

    def _ok(self, data):
        self.send_response(200)
        self.send_header("Content-type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _fout(self, bericht):
        self.send_response(500)
        self.send_header("Content-type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps({"fout": bericht}, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    try:
        from PIL import Image
        print("[Info] Pillow beschikbaar - foto's worden automatisch verkleind ✓")
    except ImportError:
        print("[Info] Tip: 'pip install Pillow' voor automatisch verkleinen van foto's")

    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        ip = "jouw-ip"

    poort = 8080
    print(f"\n Thermomix Recept App")
    print(f"{'='*40}")
    print(f"Computer:  http://localhost:{poort}")
    print(f"Telefoon:  http://{ip}:{poort}")
    print(f"{'='*40}")
    print(f"Ctrl+C om te stoppen\n")

    server = HTTPServer(("0.0.0.0", poort), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nApp gestopt.")
