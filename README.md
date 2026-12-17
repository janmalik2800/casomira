# Časomíra

Malá appka pro Windows, která měří odpracovaný čas podobně jako Time Doctor. Běží jen v počítači,
nic neposílá na žádný server. Data jsou v `%LOCALAPPDATA%\Casomira\cas.db`.

Co umí:
- start a pauza, malá lišta s časem, ikona vedle hodin
- víc projektů, mezi kterými se přepíná nahoře v okně; čas, lišta i Přehled ukazují vždy jen vybraný projekt
- po 15 minutách bez myši a klávesnice se čas zastaví a appka se zeptá, jestli to byla práce
- Přehled po dnech, týdnech a měsících a v jakých aplikacích čas běžel
- screenshoty obrazovky nedělá

## Instalace přes Claude Code

Stáhni repo příkazem `git clone https://github.com/janmalik2800/casomira` (nebo na GitHubu Code, Download ZIP),
otevři složku v Claude Code a vlož mu tohle:

```
Nainstaluj mi appku Časomíra z této složky na Windows.
1. Zkontroluj, že je nainstalovaný Python 3.11 nebo novější (příkaz py --version nebo python --version).
   Když chybí, nainstaluj ho přes winget install Python.Python.3.13 a ověř znovu.
2. Nainstaluj balíčky: python -m pip install -r requirements.txt
3. Spusť testy: python -m unittest test_jadro. Musí projít všechny.
4. Spusť appku přes pythonw.exe ze stejné instalace Pythonu: pythonw casomira.pyw
   Ověř, že běží proces pythonw s casomira.pyw a že se otevřelo okno Časomíra.
5. Udělej mi na ploše zástupce Časomíra, který spouští pythonw.exe s plnou cestou ke casomira.pyw
   a má pracovní složku nastavenou na tuto složku.
Spuštění po zapnutí počítače si zapnu sám v okně appky v Nastavení.
```

## Ruční instalace

```
python -m pip install -r requirements.txt
pythonw casomira.pyw
```

## Použití

- Projekt přepneš kliknutím na jeho název nahoře v zeleném poli. Tam taky založíš nový projekt
  nebo přejmenuješ ten vybraný. Projekty vidíš jen ty ve svém počítači.
- Pole pod názvem projektu je úkol, na kterém zrovna děláš. Každý projekt si pamatuje svůj.
- Křížek okno jen schová a čas běží dál. Úplně vypnout jde přes ikonu vedle hodin.
- Na měsíční výkaz stačí v Přehledu zvolit Měsíc a udělat screenshot.
