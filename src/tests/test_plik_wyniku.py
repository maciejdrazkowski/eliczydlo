"""Plik wynikowy z wpisem w dzienniku: skutek awarii zapisu i ponowienia.

Sprawdzamy stan bazy i dysku, a nie wywołania. Awarię zapisu pliku
symuluje atrapa `os.replace`, która zachowuje się jak cel otwarty w innym
programie (na Windows `os.replace` pada właśnie tak).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db, dziennik, plik_wyniku
from eliczydlo.core.plik_wyniku import (
    PlikWynikuError,
    ZapisPoWysylce,
    ponow_oczekujace,
    zalegly_zapis,
    zapisz_wpis_z_plikiem,
)
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import jpk as uslugi_jpk

_BAJTY = b"<JPK>tresc</JPK>"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz(conn, cel: Path) -> int:
    return zapisz_wpis_z_plikiem(
        conn, operacja="test_zapis", encja="test_plik", sciezka=cel, bajty=_BAJTY
    )


def _oczekujace(conn) -> list[int]:
    return [r[0] for r in conn.execute("SELECT wpis_id FROM plik_oczekujacy ORDER BY id")]


def _cel_otwarty(*_argumenty, **_slowa):
    raise PermissionError("plik otwarty w innym programie")


def test_plik_powstaje_dopiero_po_zatwierdzeniu_wpisu(conn, tmp_path):
    cel = tmp_path / "jpk" / "JPK.xml"
    with transakcja(conn):
        _zapisz(conn, cel)
        assert not cel.exists(), "plik nie może powstać przed commitem wpisu"
    assert cel.read_bytes() == _BAJTY
    assert _oczekujace(conn) == []


def test_wycofanie_nie_zostawia_pliku_ani_wpisu(conn, tmp_path):
    cel = tmp_path / "JPK.xml"
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            _zapisz(conn, cel)
            raise RuntimeError("awaria po zapisaniu wpisu")
    assert not cel.exists()
    assert dziennik.wpisy(conn, encja="test_plik") == []
    assert _oczekujace(conn) == []


def test_awaria_zapisu_zostawia_wpis_i_bajty_do_ponowienia(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)

    with pytest.raises(PlikWynikuError) as blad:
        _zapisz(conn, cel)

    wpis_id = blad.value.wpis_id
    assert not cel.exists()
    wpisy = dziennik.wpisy(conn, encja="test_plik")
    assert [w["id"] for w in wpisy] == [wpis_id]
    plik = json.loads(wpisy[0]["dane_po"])["plik_wynikowy"]
    assert plik["sha256"] == hashlib.sha256(_BAJTY).hexdigest()
    assert plik["bajtow"] == len(_BAJTY)
    assert _oczekujace(conn) == [wpis_id]
    assert list(tmp_path.glob(".*.tmp")) == [], "plik tymczasowy zostaje po awarii"
    assert "NIE został zapisany" in str(blad.value)
    assert "plik ponow" in str(blad.value)
    assert "Zapisz zaległe pliki" in str(blad.value)


def test_ponowienie_zapisuje_plik_z_bazy_i_oprozni_kolejke(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()

    zapisane, bledy = ponow_oczekujace(conn)

    assert zapisane == [cel]
    assert bledy == []
    assert cel.read_bytes() == _BAJTY
    assert _oczekujace(conn) == []
    assert len(dziennik.wpisy(conn, encja="test_plik")) == 1, "ponowienie nie dopisuje wpisu"


def test_ponowienie_przy_dalszej_awarii_zostawia_wiersz(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)

    zapisane, bledy = ponow_oczekujace(conn)

    assert zapisane == []
    assert len(bledy) == 1
    assert _oczekujace(conn) != [], "wiersz z bajtami musi przetrwać kolejną awarię"


def test_nowszy_zapis_tej_samej_sciezki_kasuje_starszy_oczekujacy(conn, tmp_path, monkeypatch):
    """Ponowienie nie może przywrócić starej deklaracji na miejsce nowej."""
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()

    zapisz_wpis_z_plikiem(conn, operacja="test", encja="test_plik", sciezka=cel, bajty=b"nowa tresc")
    assert ponow_oczekujace(conn) == ([], [])
    # Bez usunięcia starszego wiersza `ponow_oczekujace` nadpisałby nową treść bajtami sprzed awarii.
    assert cel.read_bytes() == b"nowa tresc"


def test_zalegly_zapis_widac_do_chwili_ponowienia(conn, tmp_path, monkeypatch):
    cel = tmp_path / "JPK.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    assert zalegly_zapis(conn, cel) is True
    monkeypatch.undo()

    ponow_oczekujace(conn)
    assert zalegly_zapis(conn, cel) is False


def test_bramka_wysylki_odmawia_pliku_z_zaleglym_zapisem(conn, tmp_path, monkeypatch):
    # Stary XML zostaje na dysku, a nowa wersja czeka w bazie: wysyłka starego pliku to błąd.
    cel = tmp_path / "JPK_V7M.xml"
    cel.write_bytes(b"<JPK>stara wersja</JPK>")
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk._wymagaj_brak_zaleglego_zapisu(conn, cel, "JPK_V7M", "2026-10")
    assert blad.value.kod == "jpk.plik_zalegly_zapis"
    assert "plik ponow" in str(blad.value)
    assert "Zapisz zaległe pliki" in str(blad.value)

    ponow_oczekujace(conn)
    uslugi_jpk._wymagaj_brak_zaleglego_zapisu(conn, cel, "JPK_V7M", "2026-10")


def test_zapis_po_wysylce_nie_przerywa_i_zostawia_plik_do_ponowienia(conn, tmp_path, monkeypatch):
    # Plik UPO nie daje się zapisać po wysyłce: błąd nie wychodzi jako wyjątek, wpis dziennika zostaje.
    cel = tmp_path / "UPO.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with ZapisPoWysylce() as zapis, transakcja(conn):
        _zapisz(conn, cel)

    assert isinstance(zapis.blad, PlikWynikuError)
    assert zalegly_zapis(conn, cel) is True
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'test_zapis'").fetchone()[0] == 1
    # Po ustąpieniu blokady ponowienie zapisuje plik z bajtów zapisanych we wpisie (`_BAJTY`).
    monkeypatch.undo()
    ponow_oczekujace(conn)
    assert cel.read_bytes() == _BAJTY


def test_ponowienie_nie_przywraca_starej_tresci_nad_nowszym_zapisem(conn, tmp_path, monkeypatch):
    """Nowszy zapis tej samej ścieżki w trakcie ponowienia zostaje na dysku.

    Dwa zaległe pliki: A i B (B ze starą treścią). Po obsłużeniu A drugie połączenie zapisuje
    B nową treścią. Ponowienie nie może napisać starych bajtów B z początku przebiegu.
    Na starym kodzie bajty B czytane są jednym SELECT na początku, więc po zapisie nowej treści
    ponowienie nadpisuje ją starą (`read_bytes() == b"stara"`)."""
    cel_a = tmp_path / "A.xml"
    cel_b = tmp_path / "B.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    for cel, bajty in ((cel_a, b"A"), (cel_b, b"stara")):
        with pytest.raises(PlikWynikuError):
            zapisz_wpis_z_plikiem(conn, operacja="test", encja="test_plik", sciezka=cel, bajty=bajty)
    monkeypatch.undo()

    drugie = db.polacz(tmp_path / "test.db")
    oryginalna = plik_wyniku._ponow_jeden

    def ponow_i_napisz_nowsza_tresc(polaczenie, oczekujacy_id):
        wynik = oryginalna(polaczenie, oczekujacy_id)
        if wynik == cel_a:
            # Blokada pisarza pierwszego połączenia jest już puszczona po obsłużeniu wiersza A.
            zapisz_wpis_z_plikiem(
                drugie, operacja="test", encja="test_plik", sciezka=cel_b, bajty=b"nowa"
            )
        return wynik

    monkeypatch.setattr(plik_wyniku, "_ponow_jeden", ponow_i_napisz_nowsza_tresc)
    try:
        ponow_oczekujace(conn)
    finally:
        drugie.close()

    assert cel_b.read_bytes() == b"nowa"
    assert _oczekujace(conn) == []


def test_zalegle_pliki_i_pozycja_diagnostyki_znikaja_po_ponowieniu(conn, tmp_path, monkeypatch):
    """Plik, którego zapis padł, widać w liście zaległych i na pozycji diagnostyki (`uwaga`, ścieżka).

    Po ponowieniu z kolejki (ta sama droga co przycisk w oknie i na stronie) plik jest na dysku,
    kolejka pusta, a pozycja wraca do `ok`. Na starym kodzie nie ma `zalegle_pliki` ani pozycji."""
    cel = tmp_path / "UPO.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    assert uslugi_eksport.zalegle_pliki(conn) == [cel]
    uwaga = uslugi_diagnostyka._policz_pozycja_zalegle(conn, sprawdzono_tekst="2026-08-28 12:00")
    assert (uwaga.obszar, uwaga.status) == ("Zaległe pliki", "uwaga")
    assert str(cel) in uwaga.szczegoly
    assert uwaga.szczegoly.startswith("Pliki niezapisane na dysku (1): ")

    monkeypatch.undo()
    zapisane, bledy = uslugi_eksport.ponow_oczekujace_plikow(conn)

    assert (zapisane, bledy) == ([cel], [])
    assert cel.read_bytes() == _BAJTY
    assert uslugi_eksport.zalegle_pliki(conn) == []
    ok = uslugi_diagnostyka._policz_pozycja_zalegle(conn, sprawdzono_tekst="2026-08-28 12:00")
    assert ok.status == "ok"


def test_pozycja_skrzynki_zaleglego_pliku_wskazuje_znany_cel_nawigacji(conn, tmp_path, monkeypatch):
    """Pozycja Skrzynki o zaległym pliku niesie etykietę celu, którą okno i strona znają (`Centrum systemu`).

    Etykieta z podpunktem nie ma wpisu w `_CELE_SKRZYNKI`, więc test zgodności celów by ją odrzucił.
    Na starym kodzie etykieta to `Centrum systemu > Diagnostyka`, asercja pada."""
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, tmp_path / "UPO.xml")

    (pozycja,) = uslugi_skrzynka._pozycje_zalegle_pliki(conn)

    assert pozycja.cel_nawigacji == "Centrum systemu"
    assert "Zapisz zaległe pliki" in pozycja.naprawa
    assert pozycja.zdanie.startswith("Pliki niezapisane na dysku (1): ")


def test_ponowienie_zapisuje_plik_w_otwartej_transakcji(conn, tmp_path, monkeypatch):
    """Zapis pliku przy ponowieniu idzie w tej samej transakcji, która czyta wiersz.

    Blokada pisarza obejmuje wtedy odczyt wiersza i zapis razem, więc drugi pisarz nie wejdzie między nimi.
    Na starym kodzie zapis idzie poza transakcją i `conn.in_transaction` przy zapisie jest False."""
    cel = tmp_path / "UPO.xml"
    monkeypatch.setattr(os, "replace", _cel_otwarty)
    with pytest.raises(PlikWynikuError):
        _zapisz(conn, cel)
    monkeypatch.undo()
    w_transakcji: list[bool] = []
    oryginalny = plik_wyniku.zapisz_atomowo

    def sledzony(sciezka, bajty, **kwargs):
        w_transakcji.append(conn.in_transaction)
        return oryginalny(sciezka, bajty, **kwargs)

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", sledzony)
    ponow_oczekujace(conn)

    assert w_transakcji == [True]
    assert cel.read_bytes() == _BAJTY


def test_wiersze_wyniku_zapisu_pusta_kolejka_tylko_gdy_obie_listy_puste():
    """Zdanie „Nie ma plików czekających na zapis.” pada tylko wtedy, gdy nic nie zapisano i nic nie padło.

    Na starym kodzie wyrażenie `[...zapisane] or [zdanie]` dodaje zdanie także przy samych błędach, więc
    pierwsza linia kłamie, gdy każdy zapis się nie udał."""
    assert uslugi_eksport.wiersze_wyniku_zapisu([], []) == ["Nie ma plików czekających na zapis."]
    assert uslugi_eksport.wiersze_wyniku_zapisu(["/a/UPO.xml"], []) == ["Zapisano: /a/UPO.xml."]
    assert uslugi_eksport.wiersze_wyniku_zapisu([], ["brak miejsca"]) == ["Nie udało się zapisać: brak miejsca"]
    assert "Nie ma plików czekających na zapis." not in uslugi_eksport.wiersze_wyniku_zapisu([], ["blad A", "blad B"])
