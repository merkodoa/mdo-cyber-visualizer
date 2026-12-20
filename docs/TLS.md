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

## Post-quantum TLS (faza 5)

TLS 1.3 uzgadnia klucz sesji grupą wymiany klucza. Klasyczne grupy (X25519, krzywe NIST)
złamałby przyszły komputer kwantowy, więc ruch nagrany dziś dałoby się odszyfrować później
(*harvest now, decrypt later*). Hybrydowa grupa **X25519MLKEM768** (RFC 10024) łączy X25519
z ML-KEM-768 (FIPS 203): klucz pozostaje tajny, dopóki trzyma się choć jeden z nich.
Certyfikaty i podpisy zostają klasyczne, bo klienci TAK nie obsługują ML-DSA.

Wymaga OpenSSL 3.5 po obu stronach (Ubuntu 24.04 i Python 3.14 mają OpenSSL 3.0).

| Strona | Jak | Grupa |
|---|---|---|
| Silnik | `.venv` na Pythonie 3.15 (OpenSSL 3.5); `PYTAK_TLS_GROUPS = X25519MLKEM768` w `config.ini` | tylko X25519MLKEM768 |
| OpenTAKServer, port 8089 | usługa `eud_handler_ssl` uruchomiona z `~/.opentakserver_venv_pq` (Python 3.12 z uv, OpenSSL 3.5, te same pakiety co OTS) | domyślnie X25519MLKEM768, klasyczne nadal przyjmowane |
| WinTAK | Windows SChannel; ML-KEM domyślnie wyłączony | prawdopodobnie X25519 (niesprawdzone) |

Silnik wypisuje wynegocjowaną grupę przy połączeniu i zapisuje ją w logu (`event: connection`, pole `tls`):

```
[+] connected (TLSv1.3, key exchange X25519MLKEM768, post-quantum)
```

Przy `PYTAK_TLS_GROUPS = X25519MLKEM768` silnik nie połączy się z serwerem bez ML-KEM (tylko ponawia próby).
Nieznana nazwa grupy albo Python bez `set_groups` kończy pracę silnika z komunikatem.

### Serwer: jak to jest zrobione i jak cofnąć

Usługa TLS ma plik nadpisujący `/etc/systemd/system/eud_handler_ssl.service.d/pq-tls.conf`,
który zmienia tylko polecenie startowe. Pozostałe usługi OTS i stare środowisko `~/.opentakserver_venv` są bez zmian.
Powrót do stanu sprzed zmiany:

```powershell
wsl -d Ubuntu-24.04 -u root -- bash -c "rm /etc/systemd/system/eud_handler_ssl.service.d/pq-tls.conf && systemctl daemon-reload && systemctl restart eud_handler_ssl"
```

Po aktualizacji OpenTAKServer trzeba zaktualizować oba środowiska (albo usunąć plik nadpisujący).

### Sprawdzenie grupy bez silnika

```powershell
py -V:3.15 -c "import socket,ssl; c=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); c.load_cert_chain('certs/mdo_engine.pem','certs/mdo_engine.key'); c.load_verify_locations('certs/ca.pem'); c.set_groups('X25519MLKEM768'); t=c.wrap_socket(socket.create_connection(('127.0.0.1',8089)),server_hostname='opentakserver'); print(t.version(), t.group())"
```
