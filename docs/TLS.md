# Konfiguracja docelowa: TLS, grupy i iconset (faza 4)

W konfiguracji docelowej każdy klient łączy się z OpenTAKServer po TLS (port 8089) własnym
certyfikatem (FR8, NFR7). Serwer rozpoznaje go po nazwie w certyfikacie i z niej bierze grupy:

| Użytkownik | Grupa | Prawa | Co widzi |
|---|---|---|---|
| `mdo_engine` (silnik) | `MDO-COMMAND` | tylko zapis | nic |
| `commander` (WinTAK dowódcy) | `MDO-COMMAND` | zapis i odczyt | pełny obraz i czat |
| `logistics` (domena logistyki) | `MDO-LOGISTICS` | zapis i odczyt | tylko znacznik własnej zdolności (FR17) |

Grupy OTS działają na całe połączenie: wiadomości bez adresata trafiają do wszystkich grup nadawcy.
Dlatego grupy oddzielają pełny obraz, a znacznik dla domeny jest adresowany przez `<dest callsign>`.

## 1. Iconset

```powershell
.\.venv\Scripts\python -m engine.iconset
```

Powstają `MDO-effects.zip` (import ręczny) i `MDO-effects-DP.zip` (paczka danych dla serwera).
Ikony są w `iconset/icons`; Node.js jest potrzebny tylko do ich przerysowania (`cd iconset`, `npm ci`, `npm run build`).
Po zmianie zestawu ikon trzeba zmienić `ICONSET_UID` w `engine/iconset.py`.

## 2. Serwer (raz)

```powershell
wsl -d Ubuntu-24.04 -u test1 -- /home/test1/.opentakserver_venv/bin/python tools/ots_setup.py
```

Skrypt tworzy grupy, użytkowników i certyfikaty oraz dodaje iconset do paczek danych serwera.
Można go uruchomić ponownie; `--renew` wystawia nowe certyfikaty.
Pliki trafiają do `certs/`. **To są klucze – nie wysyłaj ich nikomu**; git je pomija.

## 3. Silnik

W `config/config.ini` zakomentuj linię z `tcp://` i odkomentuj część TLS (wzór: `config/config.example.ini`).
Silnik sprawdza certyfikat serwera (nazwa `opentakserver`, wystawca `certs/ca.pem`). Przy złym certyfikacie
kończy pracę z komunikatem, a nie przechodzi na połączenie bez weryfikacji.

## 4. WinTAK

1. Menu ☰ → **Import** → **Importuj pliki** → `certs\commander_CONFIG.zip`.
2. W ustawieniach połączeń sieciowych wyłącz stare połączenie TCP (8088); zostaw nowe SSL (8089).
   Po TCP klient nie należy do `MDO-COMMAND`, więc nie zobaczy obrazu silnika.

## 5. Sprawdzenie FR17

W `config/engine.yaml` ustaw `domain_callsigns: {logistics: [LOG-1]}`. W drugim oknie uruchom klienta testowego:

```powershell
.\.venv\Scripts\python -m engine.listen logistics --callsign LOG-1
```

Powinien pokazać tylko `MF2.logistics`, bez jednostek, incydentów i przyczyny technicznej.

## Ograniczenia

- Dopóki port 8088 (TCP) jest otwarty, każdy może wysłać do serwera wiadomość bez uwierzytelnienia.
  W konfiguracji docelowej trzeba go wyłączyć: `sudo systemctl disable --now eud_handler`.
- OTS kieruje `<dest>` po znaku wywoławczym, który klient podaje sam. Nie chroni to przed podszyciem się
  uwierzytelnionego użytkownika pod cudzy znak.
