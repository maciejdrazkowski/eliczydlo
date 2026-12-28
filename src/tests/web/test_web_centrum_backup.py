"""Centrum / Backup na stronie: czynności lokalne (kopia z listą usuniętych
przez retencję, integralność, próbne odtworzenie z pisemnym potwierdzeniem)
oraz zlecanie wysyłek do kolejki (strona nie wykonuje sieci ani rclone).

MUTACJA-DOWOD: w `trasy/centrum_backup.py::wyslij_kopie`
zamiana `str(sciezka)` w parametrach zadania na `zrzut` (surowe pole
formularza) → czerwony `test_wysylka_sklada_sciezke_z_listy_kopii_a_nie_z_formularza`;
usunięcie `potwierdz(potwierdzenie, FRAZA_WYSYLKA)` → czerwony
`test_wysylka_bez_potwierdzenia_nie_zleca_zadania`. Usunięcie `if powod: raise`
w `wyslij_pliki` trasy → czerwony `test_wysylka_plikow_bez_celu_pokazuje_powod_i_nie_zleca`.
Po cofnięciu zielono."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi.backup import katalog_zrzutow_probnych
from eliczydlo.web.ustawienia import UstawieniaWeb, ustawienia_kont
from eliczydlo.worker import petla
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import KLUCZ_SESJI, KLUCZ_TOTP
from tests.web.pomocnicze_ekranow import TOKEN, bez_nowego_tokenu, liczba_dziennika, tekst_widoczny, wiersze

URL = "/centrum/backup"
KOLEJKA = "SELECT token_operacji, rodzaj, parametry, stan FROM kolejka_zadan ORDER BY id"

#: Świeża inicjacja podmiotu zakłada jeden cel `chmura` nieaktywny, z
#: `szyfrowanie_wymagane = true`; testy wysyłki plików włączają go w configu.
LINIA_CELU_NIEAKTYWNEGO = "aktywny = false  # DO UZUPEŁNIENIA: włączyć po skonfigurowaniu remote'u crypt"
PUSTY_REMOTE_CRYPT = 'rclone_remote_crypt = ""'
PUSTA_SCIEZKA_CELU = 'sciezka = ""'


@pytest.fixture
def ustawienia(request, podmiot_web: Path, zegar) -> UstawieniaWeb:
    """Config podmiotu wg `request.param` (pośrednio, `indirect`): `bez_celu` (domyślnie,
    cel nieaktywny), `cel_z_szyfrowaniem` (cel aktywny, szyfrowany), `cel_bez_szyfrowania` albo `cel_z_remote_crypt`
    (cel aktywny, remote crypt ustawiony)."""
    tryb = getattr(request, "param", "bez_celu")
    if tryb != "bez_celu":
        tekst = podmiot_web.read_text(encoding="utf-8")
        assert tekst.count(LINIA_CELU_NIEAKTYWNEGO) == 1, "zmieniła się linia celu w szablonie inicjacji"
        tekst = tekst.replace(LINIA_CELU_NIEAKTYWNEGO, "aktywny = true")
        if tryb == "cel_z_remote_crypt":
            # Remote crypt ustawiony i cel na nim: odmowa z configu nie pada, więc zwykłe
            # sprawdzenie gotowości doszłoby do rclone. Wymaga pustych pól z szablonu inicjacji.
            assert tekst.count(PUSTY_REMOTE_CRYPT) == 1 and tekst.count(PUSTA_SCIEZKA_CELU) == 1
            tekst = tekst.replace(PUSTY_REMOTE_CRYPT, 'rclone_remote_crypt = "gdrive-crypt"')
            tekst = tekst.replace(PUSTA_SCIEZKA_CELU, 'sciezka = "gdrive-crypt:eliczydlo"')
        if tryb == "cel_bez_szyfrowania":
            tekst = tekst.replace("szyfrowanie_wymagane = true", "szyfrowanie_wymagane = false")
        podmiot_web.write_text(tekst, encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=podmiot_web)
    return UstawieniaWeb(
        cfg=cfg,
        konta=ustawienia_kont(cfg),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
        zegar=zegar,
    )


def _atrapa_adaptera_plikow(monkeypatch) -> list[object]:
    """Podstawia `polecenia.wyslij_pliki_do_celow` (worker woła go po nazwie); zwraca listę wywołań."""
    wolania: list[object] = []

    def atrapa(cfg, conn, *, kontekst):
        wolania.append(kontekst)
        return ("gdrive:eliczydlo/biezace",)

    monkeypatch.setattr(polecenia, "wyslij_pliki_do_celow", atrapa)
    return wolania


def _atrapa_rclone(monkeypatch) -> list[list[str]]:
    """Podstawia `core.backup._rclone_uruchom`: każde wywołanie rclone zostaje zapisane
    i przerywa test. Zwraca listę wywołań."""
    wolania: list[list[str]] = []

    def atrapa(cfg, argumenty):
        wolania.append(list(argumenty))
        raise AssertionError(f"strona uruchomiła rclone: {argumenty}")

    monkeypatch.setattr(core_backup, "_rclone_uruchom", atrapa)
    return wolania


def _post(klient, csrf, akcja, token=TOKEN, **pola):
    return klient.post(f"{URL}/{akcja}", data={"csrf": csrf, "token_operacji": token, **pola})


def _kopia(klient, csrf, token=TOKEN):
    odp = _post(klient, csrf, "kopia", token)
    assert odp.status_code == 200 and "Utworzono kopię" in odp.text, odp.text
    return odp


def _nazwy_zrzutow(ustawienia) -> list[str]:
    katalog = ustawienia.cfg.katalog_glowny / "dane" / "backup"
    return sorted(p.name for p in katalog.iterdir() if p.is_file()) if katalog.is_dir() else []


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_bez_kopii_pokazuje_pusty_stan_i_nie_uruchamia_rclone(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    strona = klient.get(URL)
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    assert "Brak kopii lokalnych." in tekst
    assert "Ostatnie udane próbne odtworzenie nigdy" in tekst
    assert "nie podaje jej jako werdyktu" in tekst
    assert "SPRAWDZ ODTWORZENIE" in tekst
    assert "WYSLIJ KOPIE" not in tekst  # wysyłka kopii dopiero gdy jest kopia
    # Bez aktywnego celu wysyłka plików nie ma formularza, tylko powód.
    assert "WYSLIJ PLIKI" not in tekst
    assert "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać plików." in tekst


# Ostatnia asercja czyta formularz wysyłki z wartością nazwy zrzutu. Bez aktywnego celu formularza nie ma (C118#1).
@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("zrob_kopie_zapasowa")
def test_kopia_tworzy_plik_wpis_dziennika_i_jeden_skutek_na_token(klient, konto, csrf_sesji, ustawienia):
    assert _nazwy_zrzutow(ustawienia) == []
    odp = _kopia(klient, csrf_sesji)
    nazwy = _nazwy_zrzutow(ustawienia)
    assert len(nazwy) == 1 and nazwy[0] in odp.text
    assert liczba_dziennika(ustawienia, "backup_zrzut") == 1
    powtorka = _post(klient, csrf_sesji, "kopia")
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert _nazwy_zrzutow(ustawienia) == nazwy and liczba_dziennika(ustawienia, "backup_zrzut") == 1
    strona = klient.get(URL)
    assert nazwy[0] in strona.text and 'value="' + nazwy[0] + '"' in strona.text


@pokrywa_mutacje("sprawdz_integralnosc_bazy")
def test_integralnosc_zwraca_wynik_pragmy_i_slad(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "integralnosc")
    assert "Baza jest zdrowa" in odp.text
    n = [r[0] for r in wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'backup_sprawdz_integralnosc'")]
    assert n[0] >= 1


@pokrywa_mutacje("testuj_odtworzenie_kopii")
def test_odtworzenie_wymaga_frazy_i_zostawia_slad_w_dzienniku(klient, konto, csrf_sesji, ustawienia):
    zle = _post(klient, csrf_sesji, "odtworzenie", potwierdzenie="tak")
    assert "komunikat-blad" in zle.text and "SPRAWDZ ODTWORZENIE" in zle.text
    probne = ustawienia.cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    assert not probne.exists()
    odp = _post(klient, csrf_sesji, "odtworzenie", token=TOKEN + "2", potwierdzenie="SPRAWDZ ODTWORZENIE")
    assert "Próbne odtworzenie UDANE" in odp.text, odp.text
    assert "HX-Refresh" not in odp.headers
    # Strona nie podaje katalogu: kopia z danymi firmy została usunięta po sprawdzeniu, zrzut zrodlowy został.
    assert "usunięta po sprawdzeniu" in odp.text
    assert not any(probne.rglob("eliczydlo-odtworzona.db"))
    # Katalog sprawdzenia został pusty: kopia z danymi firmy poszła, a katalog nadrzędny zostaje.
    assert probne.is_dir() and not any(probne.iterdir())
    # Zrzut źródłowy (próbny, w `dane/backup/probne/`) przetrwał sprawdzenie; usługa kasuje tylko kopię z danymi firmy.
    zrodlo = katalog_zrzutow_probnych(ustawienia.cfg)
    assert zrodlo.is_dir() and any(p.is_file() for p in zrodlo.iterdir())
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'backup_testuj_odtworzenie'")[0][0] >= 1
    assert "nigdy" not in tekst_widoczny(klient.get(URL).text).split("Ostatnie udane próbne odtworzenie")[1][:12]


def test_wysylka_bez_potwierdzenia_nie_zleca_zadania(klient, konto, csrf_sesji, ustawienia):
    _kopia(klient, csrf_sesji)
    nazwa = _nazwy_zrzutow(ustawienia)[0]
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="tak")
    assert "WYSLIJ KOPIE" in odp.text and "komunikat" not in odp.text.replace("zadanie", "")
    plik = _post(klient, csrf_sesji, "pliki", token=TOKEN + "p", potwierdzenie="")
    assert "WYSLIJ PLIKI" in plik.text
    assert wiersze(ustawienia, KOLEJKA) == []


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("wyslij_kopie_do_celow")
def test_wysylka_sklada_sciezke_z_listy_kopii_a_nie_z_formularza(klient, konto, csrf_sesji, ustawienia):
    _kopia(klient, csrf_sesji)
    nazwa = _nazwy_zrzutow(ustawienia)[0]
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="WYSLIJ KOPIE", sciezka="/etc/passwd")
    assert odp.status_code == 200 and "backup_wyslij" in odp.text
    zadania = wiersze(ustawienia, KOLEJKA)
    assert len(zadania) == 1 and zadania[0][1] == "backup_wyslij" and zadania[0][3] == "oczekuje"
    sciezka = json.loads(zadania[0][2])["zrzut"].replace("\\", "/")
    assert sciezka.endswith("/dane/backup/" + nazwa) and "passwd" not in sciezka
    #: ten sam token = to samo zadanie, bez drugiego wiersza.
    _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="WYSLIJ KOPIE")
    assert len(wiersze(ustawienia, KOLEJKA)) == 1


@pokrywa_mutacje("wyslij_kopie_do_celow")
def test_wysylka_kopii_bez_aktywnego_celu_pokazuje_powod_i_nie_zleca(klient, konto, csrf_sesji, ustawienia):
    _kopia(klient, csrf_sesji)
    nazwa = _nazwy_zrzutow(ustawienia)[0]
    powod = "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać kopii."
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="WYSLIJ KOPIE")
    assert powod in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []
    strona = tekst_widoczny(klient.get(URL).text)
    assert powod in strona and "WYSLIJ KOPIE" not in strona


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pytest.mark.parametrize("zrzut", ["../eliczydlo.db", "/etc/passwd", "nie-ma-takiej.db", ""])
def test_wysylka_zrzutu_spoza_listy_jest_odmowiona(klient, konto, csrf_sesji, ustawienia, zrzut):
    _kopia(klient, csrf_sesji)
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "x", zrzut=zrzut, potwierdzenie="WYSLIJ KOPIE")
    assert "wśród kopii lokalnych" in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("wyslij_pliki_do_celow")
def test_wysylka_plikow_z_potwierdzeniem_zleca_zadanie_i_woła_adapter(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    wolania = _atrapa_adaptera_plikow(monkeypatch)
    odp = _post(klient, csrf_sesji, "pliki", potwierdzenie="WYSLIJ PLIKI", sciezka="/etc", rclone_exe="x")
    assert odp.status_code == 200 and "backup_pliki" in odp.text
    zadania = wiersze(ustawienia, KOLEJKA)
    # Parametry zadania są puste: o zakresie decyduje adapter, nie pole formularza.
    assert [(z[1], json.loads(z[2]), z[3]) for z in zadania] == [("backup_pliki", {}, "oczekuje")]
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert len(wolania) == 1


@pokrywa_mutacje("wyslij_pliki_do_celow")
def test_wysylka_plikow_bez_celu_pokazuje_powod_i_nie_zleca(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch):
    wolania = _atrapa_adaptera_plikow(monkeypatch)
    odp = _post(klient, csrf_sesji, "pliki", potwierdzenie="WYSLIJ PLIKI")
    assert "Brak aktywnych celów backupu w config.toml" in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is None and wolania == []


@pytest.mark.parametrize("ustawienia", ["cel_bez_szyfrowania"], indirect=True)
@pokrywa_mutacje("wyslij_pliki_do_celow")
def test_wysylka_plikow_bez_szyfrowania_pokazuje_powod_i_nie_zleca(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    wolania = _atrapa_adaptera_plikow(monkeypatch)
    # Jinja escapuje apostrof, więc sprawdzamy fragment bez cudzysłowów wokół nazwy celu.
    strona = tekst_widoczny(klient.get(URL).text)
    assert "nie wymaga szyfrowania" in strona
    assert "WYSLIJ PLIKI" not in strona
    odp = _post(klient, csrf_sesji, "pliki", potwierdzenie="WYSLIJ PLIKI")
    assert "nie wymaga szyfrowania" in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is None and wolania == []


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("wyslij_pliki_do_celow")
def test_wysylka_plikow_bez_potwierdzenia_nie_woła_adaptera(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    wolania = _atrapa_adaptera_plikow(monkeypatch)
    for numer, potwierdzenie in enumerate(("", "WYSLIJ KOPIE")):
        odp = _post(klient, csrf_sesji, "pliki", token=TOKEN + str(numer), potwierdzenie=potwierdzenie)
        assert "WYSLIJ PLIKI" in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []
    assert petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa) is None and wolania == []


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
def test_formularze_wysylki_odnawiaja_token_tylko_po_konflikcie(klient, konto, csrf_sesji, ustawienia):
    """Wysyłka kopii i plików idzie kolejką, więc jej formularz dostaje nowy token dopiero po odpowiedzi 409
    (`data-nowy-token-po-konflikcie`, `ui.js`). Po przyjętej albo nieudanej wysyłce token zostaje: ponowne kliknięcie
    nie zleca tej samej wysyłki drugi raz."""
    _kopia(klient, csrf_sesji)
    strona = klient.get(URL).text
    for akcja in ("/centrum/backup/wyslij", "/centrum/backup/pliki"):
        tag = re.search(r'<form[^>]*action="' + re.escape(akcja) + r'"[^>]*>', strona)
        assert tag is not None, akcja
        assert "data-nowy-token-po-konflikcie" in tag.group(0), akcja
        assert not re.search(r"\sdata-nowy-token[\s>]", tag.group(0)), akcja


# Nazwa kopii, SHA-256, wynik PRAGMA i komunikat odtworzenia są tylko w odpowiedzi. Bez przeładowania
# widok ich nie gubi, a formularz zostaje przy tym samym tokenie (nowy zapis daje skrót danych).


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("zrob_kopie_zapasowa")
def test_kopia_bez_przeladowania_pokazuje_nazwe_i_daje_nowy_token(klient, konto, csrf_sesji, ustawienia):
    odp = _kopia(klient, csrf_sesji)

    (nazwa,) = _nazwy_zrzutow(ustawienia)
    assert "HX-Refresh" not in odp.headers
    assert nazwa in odp.text
    bez_nowego_tokenu(odp.text)


def test_integralnosc_bez_przeladowania_pokazuje_wynik_i_daje_nowy_token(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "integralnosc")

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Baza jest zdrowa" in odp.text
    bez_nowego_tokenu(odp.text)


def test_integralnosc_uszkodzonej_bazy_to_ostrzezenie_z_osobnymi_wierszami(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    """Uszkodzona baza na Centrum > Backup to ostrzeżenie z każdą usterką w osobnym wierszu i instrukcją odtworzenia.

    Stary kod oddawał wynik jako zwykły udany (`komunikat-ok`), a wszystkie linie zlewały się w jeden ciąg. Oczekiwane:
    brak `komunikat-ok`, klasa ostrzeżenia albo błędu, usterki w osobnych wierszach, „Nie zapisuj dalej” w wyniku.
    """
    monkeypatch.setattr(
        polecenia,
        "sprawdz_integralnosc_bazy",
        lambda _cfg, _conn, *, kontekst: "row 1 missing from index\nCHECK constraint failed in t",
    )

    odp = _post(klient, csrf_sesji, "integralnosc")

    assert odp.status_code == 200, odp.text
    assert "komunikat-ok" not in odp.text
    assert "<p>row 1 missing from index</p>" in odp.text
    assert "<p>CHECK constraint failed in t</p>" in odp.text
    assert "Nie zapisuj dalej" in odp.text


def test_nieudane_odtworzenie_bez_przeladowania_zostawia_komunikat_i_nowy_token(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "odtworzenie", potwierdzenie="tak")

    assert "komunikat-blad" in odp.text and "SPRAWDZ ODTWORZENIE" in odp.text
    assert "HX-Refresh" not in odp.headers
    bez_nowego_tokenu(odp.text)


@pytest.mark.parametrize("ustawienia", ["cel_z_remote_crypt"], indirect=True)
def test_strona_nie_zna_stanu_szyfrowania_wiec_nie_pokazuje_gotowosci(ustawienia, baza_ksiegowa, monkeypatch):
    wolania = _atrapa_rclone(monkeypatch)
    stan = polecenia.pobierz_stan_kopii_lokalny(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    assert stan.powod_blokady_wysylki == ""
    assert wolania == []


@pytest.mark.parametrize("ustawienia", ["cel_z_remote_crypt"], indirect=True)
def test_strona_z_aktywnym_celem_nie_uruchamia_rclone(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    """Strona nie uruchamia programów z configu także wtedy, gdy cel jest aktywny i remote
    crypt jest ustawiony: zwykłe sprawdzenie gotowości doszłoby do `rclone listremotes`
    w procesie strony. Strona podaje `sprawdz_crypt=lambda _cfg: ""` (klienci/polecenia.py).

    MUTACJA: usunięcie tej lambdy z `pobierz_stan_kopii_lokalny` — atrapa zapisze wywołanie
    `listremotes` i test czerwienieje."""
    wolania = _atrapa_rclone(monkeypatch)
    strona = klient.get(URL)
    assert strona.status_code == 200
    assert wolania == []
    assert "WYSLIJ PLIKI" in tekst_widoczny(strona.text)


@pytest.mark.parametrize("ustawienia", ["cel_z_szyfrowaniem"], indirect=True)
@pokrywa_mutacje("zrob_kopie_zapasowa")
def test_kopia_nazywa_zrzuty_skasowane_przez_retencje(klient, konto, csrf_sesji, ustawienia):
    """Retencja kasuje stare zrzuty w tym samym kliknięciu, które robi kopię. Odpowiedź
    ma podać ich NAZWY (jedyna informacja, że właściciel stracił pliki), a pliki mają
    zniknąć. Dziesięć świeżych dni zostaje: mieści się w oknie retencji i w minimum dni.

    MUTACJA: usunięcie gałęzi `if usuniete` w `web/trasy/centrum_backup.py::utworz_kopie`
    (odpowiedź z samym „Retencja nie usunęła”) — ten test czerwienieje."""
    katalog = ustawienia.cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True, exist_ok=True)
    dzis = datetime.now(timezone.utc).date()
    swieze = [f"eliczydlo-{dzis - timedelta(days=dni):%Y%m%d}T120000Z.db" for dni in range(1, 11)]
    stare = ["eliczydlo-20000101T000000Z.db", "eliczydlo-20000102T000000Z.db"]
    for nazwa in swieze + stare:
        (katalog / nazwa).write_bytes(b"zrzut testowy")

    odp = _kopia(klient, csrf_sesji)

    assert "Retencja usunęła stare kopie" in odp.text
    for nazwa in stare:
        assert nazwa in odp.text
        assert not (katalog / nazwa).exists()
    for nazwa in swieze:
        assert (katalog / nazwa).exists()
    assert len(_nazwy_zrzutow(ustawienia)) == len(swieze) + 1
