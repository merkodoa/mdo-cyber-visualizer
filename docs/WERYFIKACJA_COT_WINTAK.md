# Weryfikacja mapowania CoT w WinTAK-CIV – instrukcja krok po kroku

Cel: każdy wiersz tabeli `tab:cot-mapping` (rozdział 3 pracy) wysłać do WinTAK
jako prawdziwy komunikat CoT, sprawdzić, co klient wyświetla, i zapisać wynik.
To zamyka `[TODO: … checked against WinTAK]` oraz `(VERIFY)` w sekcji Dissemination.

Narzędzia w repozytorium:

| Plik | Do czego |
|---|---|
| `engine/iconset.py` | buduje iconset (`iconset/build/MDO-iconset.zip`) z trzema ikonami testowymi |
| `engine/verify_cot.py` | wysyła jeden wiersz tabeli na raz (`--row …`) |
| `engine/hello_cot.py` | test połączenia z serwerem |

Wszystkie polecenia uruchamiasz w PowerShell w folderze `C:\Users\Antek\Desktop\mdo-cyber-visualizer`.

---

## Krok 1 – Uruchom OpenTAKServer

OTS działa w WSL (`Ubuntu-24.04`) i jego usługi startują same razem z systemem Ubuntu.
**Ale WSL wyłącza się kilka sekund po zamknięciu ostatniego terminala Ubuntu – razem z OTS.**

1. Otwórz osobne okno PowerShell i wpisz:
   ```powershell
   wsl -d Ubuntu-24.04
   ```
   **Zostaw to okno otwarte przez cały czas testów** (możesz je zminimalizować).
2. W tym oknie (już w Ubuntu) sprawdź, czy usługi działają:
   ```bash
   systemctl is-active opentakserver eud_handler cot_parser rabbitmq-server nginx
   ```
   Wszystkie linie powinny mówić `active`.
3. Sprawdź, czy port CoT nasłuchuje (po starcie może to potrwać ok. 30 s):
   ```bash
   ss -ltn | grep 8088
   ```
   Powinna pojawić się linia z `0.0.0.0:8088`. Jeśli nie – odczekaj chwilę i powtórz.
4. (Opcjonalnie) panel WWW: w przeglądarce `https://127.0.0.1` (ostrzeżenie o certyfikacie jest normalne).

## Krok 2 – Uruchom WinTAK-CIV i połącz z serwerem

1. Uruchom WinTAK-CIV.
2. Jeśli połączenie z serwerem nie jest jeszcze skonfigurowane: w ustawieniach sieci
   (Network / Manage Server Connections) dodaj serwer: adres `127.0.0.1`, port `8088`, protokół **TCP**.
3. Wskaźnik połączenia z serwerem powinien być zielony.

## Krok 3 – Sprawdź połączenie testowymi znacznikami

```powershell
.\.venv\Scripts\python -m engine.hello_cot --count 1
```

Na mapie w okolicy Warszawy powinny pojawić się: `SATCOM GS-01`, `1 INF COY`, `HOSTILE ARMOR`.

- Jeśli pojawił się błąd `cannot reach tcp://127.0.0.1:8088` → wróć do kroku 1 (WSL wyłączony lub port jeszcze nie wstał).
- Jeśli skrypt mówi „sent”, ale na mapie nic nie ma → sprawdź połączenie WinTAK (krok 2). Ostatecznie w `config\config.ini`
  zamień `127.0.0.1` na IP z polecenia `hostname -I` w Ubuntu (zarówno w skrypcie, jak i w WinTAK).

## Krok 4 – Zbuduj iconset

```powershell
.\.venv\Scripts\python -m engine.iconset
```

Powstaje `iconset\build\MDO-iconset.zip` (oraz luźne pliki PNG w tym samym folderze – możesz je otworzyć i obejrzeć).
Zawartość ZIP-a:

```
iconset.xml
MDO/incident.png            pomarańczowy romb   – incydent
MDO/mission_function.png    niebieski kwadrat   – funkcja misji
MDO/mfcr.png                fioletowe koło      – podsumowanie MFCR
```

Komunikaty CoT wskazują ikonę ścieżką `6f1c2a4e-8b7d-4c3e-9a51-2d0e7f3b9c11/MDO/incident.png` (UID iconsetu / grupa / plik).
Ikony są tymczasowe – później możesz podmienić PNG na docelowe, zostawiając te same nazwy plików.

## Krok 5 – Zaimportuj iconset do WinTAK

1. W WinTAK otwórz zakładkę **Import** (na dole prawego panelu) i wskaż `iconset\build\MDO-iconset.zip`
   (WinTAK zwykle przyjmuje też przeciągnięcie pliku ZIP na mapę).
2. WinTAK nie ma osobnego „Iconset Managera”: kliknij na wstążce **Punkty**, rozwiń listę u góry panelu
   (domyślnie „Znaczniki”) i sprawdź, że na końcu jest **MDO Cyber** z trzema ikonami
   (pomarańczowy romb, fioletowe koło, niebieski kwadrat).
3. **Jeśli iconset się nie zaimportował albo ikony później się nie pokazują**, zbuduj go w drugim wariancie
   (nazwy ikon z folderem) i zaimportuj ponownie:
   ```powershell
   .\.venv\Scripts\python -m engine.iconset --name-style path
   ```
   Jeśli nadal nie działa: utwórz w WinTAK/ATAK dowolny własny iconset, wyeksportuj go i porównaj jego `iconset.xml`
   z naszym – zapisz różnicę (to też jest wynik do pracy).

## Krok 6 – Wysyłaj wiersze tabeli po jednym

Lista wierszy:

```powershell
.\.venv\Scripts\python -m engine.verify_cot --list
```

Przy każdym wierszu: **wyślij → spójrz na mapę → zrób zrzut (Win+Shift+S) → zapisz wynik w tabeli z kroku 8.**
Obiekty zostają na mapie 10 minut (`--stale 600`), chyba że zaznaczono inaczej.

| # | Polecenie | Co powinno być widać w WinTAK |
|---|---|---|
| 1 | `.\.venv\Scripts\python -m engine.verify_cot --row unit` | niebieski symbol piechoty „1 INF COY” |
| 2 | `.\.venv\Scripts\python -m engine.verify_cot --row status` | pomarańczowy okrąg (ok. 400 m) wokół jednostki z etykietą „1 INF COY - DEGRADED” |
| 2b | `.\.venv\Scripts\python -m engine.verify_cot --row status --color red` | **ten sam** okrąg zmienia kolor na czerwony (nie pojawia się drugi) |
| 3 | `.\.venv\Scripts\python -m engine.verify_cot --row asset` | symbol instalacji „SATCOM GS-01” |
| 4 | `.\.venv\Scripts\python -m engine.verify_cot --row incident` | pomarańczowy romb (Twoja ikona) „ACM MANIPULATION” obok stacji |
| 5 | `.\.venv\Scripts\python -m engine.verify_cot --row ew-area` | duży, półprzezroczysty czerwony okrąg „JAMMING AREA” |
| 6 | `.\.venv\Scripts\python -m engine.verify_cot --row link` | (A) czy WinTAK rysuje cokolwiek dla `<link>` w jednostce; (B) żółta linia od stacji do jednostki |
| 7 | `.\.venv\Scripts\python -m engine.verify_cot --row mf` | dwa niebieskie kwadraty na wschód od HQ z etykietami „MF1 C2 LINK 35/60% TTMI 45m” i „MF2 RESUPPLY 100/70%” – **czy etykiety są widoczne bez klikania i czy nie są obcięte** |
| 8 | kliknij okrąg z wiersza 2 i znacznik MF1 | **cały** tekst remarks (punkt decyzyjny, przywrócenie, „As of 13:15”, przyczyna) |
| 9 | `.\.venv\Scripts\python -m engine.verify_cot --row mfcr` | fioletowe koło z etykietą „MFCR 3/4” |
| 10 | `.\.venv\Scripts\python -m engine.verify_cot --row chat` | wiadomość od „MDO ENGINE” w czacie WinTAK (All Chat Rooms) |
| 11 | `.\.venv\Scripts\python -m engine.verify_cot --row stale` | znacznik „STALE TEST 30s” **znika sam po ok. 30 s** (zmierz czas) |
| 12 | zob. krok 7 | znacznik dociera tylko do wskazanego klienta |
| 11b | `.\.venv\Scripts\python -m engine.verify_cot --row delete` | wyszarzały „STALE TEST 30s” **znika natychmiast** (usuwanie innego obiektu: `--uid VERIFY-MF1`) |

Uwaga: skrypt przed każdym wierszem wysyła własny znacznik **„MDO ENGINE”** (przy HQ). To celowe: OpenTAKServer
uznaje pierwszy komunikat z `<contact>` na połączeniu TCP za pozycję samego klienta. Bez tego pierwszy obiekt testowy
był rejestrowany jako „urządzenie”, a po rozłączeniu serwer rozsyłał dla niego komunikat odłączenia; zdarzało się też,
że komunikaty w ogóle nie były rozsyłane. „MDO ENGINE” jest też nadawcą wiadomości GeoChat.

Cały obraz naraz (wiersze 1–9) – przydatne do zrzutu ekranu do pracy:

```powershell
.\.venv\Scripts\python -m engine.verify_cot --row all
```

Treść wysłanego XML-a (do załącznika) uzyskasz, dodając `--dry-run`, np.:

```powershell
.\.venv\Scripts\python -m engine.verify_cot --row status --dry-run > docs\xml_status.txt
```

## Krok 7 – Test „tylko dla jednej domeny” (wiersz 12)

Co ustaliłem w kodzie OpenTAKServer 1.8.3 (`eud_handler`, `cot_parser`):

- **Grupy OTS działają tylko dla klientów połączonych przez TLS (port 8089) i zalogowanych jako użytkownik.**
  Wszystko, co przychodzi przez TCP bez adresata, trafia do wspólnej grupy `__ANON__`, którą widzą wszyscy klienci TCP.
- **Adresowanie do konkretnego klienta działa także przez TCP**: komunikat z `<marti><dest callsign="X"/></marti>`
  OTS kieruje wyłącznie do klienta o callsignie X (i wtedy nie wysyła go do `__ANON__`).

Test:
1. Podłącz drugiego klienta (ATAK-CIV w emulatorze Androida albo na telefonie) do tego samego serwera (TCP 8088)
   i nadaj mu callsign, np. `LOG-1`.
2. Wyślij:
   ```powershell
   .\.venv\Scripts\python -m engine.verify_cot --row dest --to LOG-1
   ```
3. Oczekiwany wynik: znacznik „LOG: RESUPPLY DEGRADED” z obejściem w remarks widzi **tylko** `LOG-1`, a WinTAK – nie.

Wniosek do pracy: w prototypie (TCP) FR17 realizuje się przez adresowanie `<dest callsign>`;
w konfiguracji docelowej (TLS) można użyć grup OTS. Tym zastępujesz `(VERIFY)` w sekcji Dissemination.

## Krok 8 – Zapisuj wyniki

Skopiuj tabelę i wypełniaj ją po każdym teście:

| # | Wiersz | Wysłany typ CoT | Wynik (działa / częściowo / nie działa) | Uwagi | Zrzut |
|---|---|---|---|---|---|
| 1 | Unit | `a-f-G-U-C-I` | | | |
| 2 | Status ring | `u-d-c-c` + `ellipse`, `strokeColor` | | zmiana koloru? | |
| 3 | Physical asset | `a-f-G-I` | | | |
| 4 | Incident | `a-u-G` + `usericon` | | | |
| 5 | EW area | `u-d-c-c` + `fillColor` | | | |
| 6A | Dependency (`<link>`) | `link` w jednostce | | | |
| 6B | Dependency (linia) | `u-d-f` | | | |
| 7 | MF marker | `a-u-G` + `usericon`, etykieta w `callsign` | | długość etykiety? | |
| 8 | Remarks | `<remarks>` | | cały tekst? | |
| 9 | MFCR | `a-u-G` + `usericon` | | | |
| 10 | GeoChat | `b-t-f` + `__chat` | | | |
| 11 | Wygasanie | `stale` = 30 s | | czas zniknięcia: … s | |
| 12 | Adresowanie | `<marti><dest callsign>` | | | |

## Krok 9 – Jeśli coś nie działa

To też jest wynik (odpowiedź na RQ2: co da się przekazać w ograniczeniach CoT). Wybierz działający wariant i opisz zmianę:

| Problem | Alternatywa |
|---|---|
| etykieta MF obcięta / za długa | krótszy zapis, np. `MF1 35/60 45m`, a reszta w remarks |
| okrąg (`u-d-c-c`) się nie wyświetla | znacznik z kolorową ikoną statusu zamiast okręgu |
| kolor okręgu się nie zmienia | wysłać nowy obiekt (nowy `uid`) i usuwać stary krótkim `stale` |
| własna ikona się nie pokazuje | sprawdź import iconsetu (krok 5), wariant `--name-style path` |
| GeoChat nie dochodzi | powiadomienie jako znacznik z etykietą przy HQ |
| `<link>` w jednostce nic nie rysuje | zostaw tylko linię `u-d-f` (wariant B) |

Daj znać, co nie działa – poprawię skrypt.

## Krok 10 – Wpisz wyniki do pracy

1. **Tabela `tab:cot-mapping`**: popraw wiersze, które zmieniłeś; usuń `[TODO: … checked against WinTAK]`.
2. **Sekcja Dissemination**: zamień `(VERIFY)` na wniosek z kroku 7.
3. **Rozdział 4 (Implementation)**: dodaj podsekcję np. *Verification of the CoT Mapping in WinTAK-CIV* z tabelą
   wyników (krok 8, po angielsku) i 2–3 zrzutami (okrąg statusu, kolumna funkcji misji, czat).
4. **Załącznik** (opcjonalnie): XML wysłanych komunikatów z `--dry-run`.

## Na koniec

Zamknij okno z `wsl -d Ubuntu-24.04` – WSL i OTS same się wyłączą.
