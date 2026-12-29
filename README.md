# Govbot – nya ärenden från Granskningsnämnden

Det här repot hämtar nya granskningsärenden från Mediemyndighetens publika webbdiarium och sparar dem som JSON. Ett annat system kan läsa `data/latest.json` varje dag.

## Vad som körs

GitHub Actions kör `scripts/collect_cases.py` vardagar kl. 05:30 UTC (06:30 eller 07:30 svensk tid) och kan också startas manuellt. Skriptet:

1. Hämtar den anonyma token som webbdiariets frontend använder.
2. Söker Granskning-ärenden från de senaste 10 dagarna.
3. Jämför mot `data/seen.json` och skriver bara tidigare osedda ärenden till `data/latest.json`.
4. Uppdaterar `data/seen.json` med alla ärendenummer som hämtades.

`data/latest.json` skrivs om vid varje körning, även när `new_cases` är tom, så `generated_at` visar att jobbet har kört. Vid första körningen räknas bara ärenden registrerade idag och igår som nya. Övriga markeras som sedda.

Om ett ärende har handlingar sparas dokumenttitlar. Nedladdningsbara filer läggs under `data/files/`.

Webbdiariet har ingen Angular-rutt som öppnar ett enskilt ärende via URL, så posterna saknar `url`.

## Nätverk

API:t ligger på port 8443. GitHub-hostade runners når just nu inte diariets värd direkt. Workflowen försöker först en direkt anslutning och går annars via Tor med svensk utgångsnod.

## Filer

- `data/latest.json` – senaste körningen och de nya ärendena
- `data/seen.json` – ärendenummer som redan har rapporterats
- `scripts/collect_cases.py` – insamlingen
- `.github/workflows/collect-cases.yml` – schemat
