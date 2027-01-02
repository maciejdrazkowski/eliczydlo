"""Lista zmian danych firmy i wycofanie ostatniej zmiany: przykłady ZF, akceptacja i zamknięty okres."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import StatusRejestracji, ZmianaDanych
from eliczydlo.moduly.rdzen.dane_profile import ZmienVat
from eliczydlo.moduly.rdzen.dane_zmiany_firmy import PokazZmiany, WycofajZmiane
from eliczydlo.moduly.rdzen.operacje_zmiany_firmy import OPERACJE_ZMIANY_FIRMY
from eliczydlo.moduly.rdzen.usluga_firma import KLUCZ_ADRESU, KLUCZ_EMAILU, KLUCZ_TELEFONU, dane_podatnika, zmien_firme
from eliczydlo.moduly.rdzen.usluga_profile import zmien_profil_vat
from eliczydlo.moduly.rdzen.usluga_zmiany_firmy import podglad_wycofaj_zmiane, wycofaj_zmiane, zmiany_firmy
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.moduly.rdzen.test_firma import _firma_w_bazie, _kontekst, _zmien_firme, przepisy  # noqa: F401
from tests.moduly.rdzen.test_profile import TERAZ
from tests.moduly.rdzen.test_profile import _kontekst as _kontekst_profilu

ZMIANA_10_03 = date(2026, 3, 10)
ZMIANA_20_03 = date(2026, 3, 20)


def _zegar(k: Kontekst, dzien: date) -> Kontekst:
    """Ten sam kontekst z zegarem ustawionym na dzień. Zdanie zgłoszenia liczy się na dziś."""
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC)))


def _zmien_nazwe(k: Kontekst, od: date, nazwa: str) -> int:
    return zmien_firme(k, _zmien_firme(od=od, nazwa=nazwa)).zmiany[0].id


def _zamknij_vat(k: Kontekst, od: date, do: date) -> None:
    with transakcja(k.conn):
        k.conn.execute(
            'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (\'vat\', ?, ?, ?)',
            (od.isoformat(), do.isoformat(), TERAZ.isoformat()),
        )


def _adres_na(k: Kontekst, dzien: date) -> dict[str, str | None]:
    # Porównuje się wartość adresu, a nie napis. Zapis z `ensure_ascii` i z `\u` to ta sama wartość.
    tekst = usluga_zapisy.ustawienie_na(k, KLUCZ_ADRESU, dzien)
    assert tekst is not None
    dane: dict[str, str | None] = json.loads(tekst)
    return dane


def test_zf01_zmiana_adresu_ma_termin_i_zdanie(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmien_firme(k, replace(_zmien_firme(od=ZMIANA_10_03), adres_miejscowosc="Gdańsk", adres_ulica="Krótka"))
    lista = zmiany_firmy(_zegar(k, date(2026, 3, 12)), PokazZmiany())
    assert len(lista.wiersze) == 1
    wiersz = lista.wiersze[0]
    assert wiersz.zmiana is ZmianaDanych.ADRES
    assert wiersz.termin == date(2026, 3, 17)
    assert wiersz.zdanie == "Zgłoś do 17.03.2026."


def test_zf02_po_terminie_zdanie_mowi_o_minieciu(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmien_firme(k, replace(_zmien_firme(od=ZMIANA_10_03), adres_miejscowosc="Gdańsk", adres_ulica="Krótka"))
    lista = zmiany_firmy(_zegar(k, date(2026, 3, 20)), PokazZmiany())
    assert lista.wiersze[0].zdanie == "Termin minął 17.03.2026."


def test_zf03_wycofanie_zmiany_adresu_przywraca_poprzedni(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    wynik = zmien_firme(k, replace(_zmien_firme(od=ZMIANA_10_03), adres_miejscowosc="Gdańsk", adres_ulica="Krótka"))
    zmiana_id = wynik.zmiany[0].id
    wycofaj_zmiane(k, WycofajZmiane(zmiana_id=zmiana_id, powod="Pomyłka w adresie."))
    # Adres na 10.03 ma tę samą wartość co dzień wcześniej, a lista nie pokazuje już zmiany.
    assert _adres_na(k, ZMIANA_10_03) == _adres_na(k, date(2026, 3, 9))
    assert zmiany_firmy(k, PokazZmiany()).wiersze == ()


def test_zf04_wycofanie_starszej_zmiany_odmawia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    starsza = _zmien_nazwe(k, ZMIANA_10_03, "Pierwsza nazwa")
    _zmien_nazwe(k, ZMIANA_20_03, "Druga nazwa")
    with pytest.raises(Odmowa) as blad:
        wycofaj_zmiane(k, WycofajZmiane(zmiana_id=starsza, powod="Zmieniono zdanie."))
    assert blad.value.kod == "rdzen.zmiana_nie_ostatnia"
    assert blad.value.pole == "zmiana_id"
    # Odmowa nic nie zmienia: nazwa zostaje, a obie zmiany są na liście.
    assert usluga_zapisy.ustawienie_na(k, "firma.nazwa", ZMIANA_20_03) == "Druga nazwa"
    assert len(zmiany_firmy(k, PokazZmiany()).wiersze) == 2


def test_zf05_wycofanie_pierwszego_telefonu_daje_brak(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    wynik = zmien_firme(k, _zmien_firme(od=ZMIANA_10_03, telefon="600100200"))
    telefon_id = next(z.id for z in wynik.zmiany if z.zmiana is ZmianaDanych.KONTAKT)
    wycofaj_zmiane(k, WycofajZmiane(zmiana_id=telefon_id, powod="Telefon był błędny."))
    assert dane_podatnika(k, ZMIANA_10_03).telefon is None


def test_zf06_wycofanie_zmiany_kontaktu_przywraca_oba(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    wynik = zmien_firme(k, _zmien_firme(od=ZMIANA_10_03, email="nowy@example.pl", telefon="600100200"))
    wycofaj_zmiane(k, WycofajZmiane(zmiana_id=wynik.zmiany[0].id, powod="Kontakt wrócił do poprzedniego."))
    dane = dane_podatnika(k, ZMIANA_10_03)
    assert dane.email is None
    assert dane.telefon is None
    assert usluga_zapisy.ustawienie_na(k, KLUCZ_EMAILU, ZMIANA_10_03) == ""
    assert usluga_zapisy.ustawienie_na(k, KLUCZ_TELEFONU, ZMIANA_10_03) == ""


def test_zf07_nieistniejacy_numer_i_pusty_powod_odmawiaja(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmiana_id = _zmien_nazwe(k, ZMIANA_10_03, "Nowa nazwa")
    with pytest.raises(Odmowa) as blad_numeru:
        wycofaj_zmiane(k, WycofajZmiane(zmiana_id=zmiana_id + 1000, powod="Powód."))
    assert blad_numeru.value.kod == "rdzen.zmiany_nie_ma"
    assert blad_numeru.value.pole == "zmiana_id"
    with pytest.raises(Odmowa) as blad_powodu:
        wycofaj_zmiane(k, WycofajZmiane(zmiana_id=zmiana_id, powod="   "))
    assert blad_powodu.value.kod == "rdzen.powod_pusty"
    # Po odmowie powodu zmiana nadal jest czynna i wycofuje się ją poprawnie.
    assert len(zmiany_firmy(k, PokazZmiany()).wiersze) == 1


def test_zf08_bez_zmian_lista_jest_pusta(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    assert zmiany_firmy(k, PokazZmiany()).wiersze == ()
    assert OPERACJE_ZMIANY_FIRMY[0].wynik.pusto == "Nie ma jeszcze zapisanych zmian."


def test_wycofanie_ostatniej_zmiany_przywraca_wartosc_sprzed_zmiany(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    pierwsza = _zmien_nazwe(k, ZMIANA_10_03, "Pierwsza nazwa")
    ostatnia = _zmien_nazwe(k, ZMIANA_20_03, "Druga nazwa")
    podglad = podglad_wycofaj_zmiane(k, WycofajZmiane(zmiana_id=ostatnia, powod="Pomyłka."))
    assert podglad.jest == "Druga nazwa"
    assert podglad.wroci == "Pierwsza nazwa"
    wycofaj_zmiane(k, WycofajZmiane(zmiana_id=ostatnia, powod="Pomyłka."))
    assert usluga_zapisy.ustawienie_na(k, "firma.nazwa", ZMIANA_20_03) == "Pierwsza nazwa"
    # Zostaje tylko pierwsza zmiana, która teraz jest ostatnią.
    wiersze = zmiany_firmy(k, PokazZmiany()).wiersze
    assert [wiersz.id for wiersz in wiersze] == [pierwsza]
    assert wiersze[0].ostatnia is True


def test_zamkniety_okres_zmiana_danych_firmy_przechodzi_i_wycofuje_sie(
    przepisy: ZbiorPrzepisow, tmp_path: Path
) -> None:
    # Dane firmy nie są danymi ksiąg, więc zamknięty okres ich nie blokuje. Tak samo jak przy `zmien_firme`.
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    _zamknij_vat(k, date(2026, 3, 1), date(2026, 5, 31))
    zmiana_id = _zmien_nazwe(k, ZMIANA_10_03, "Nowa nazwa w zamkniętym okresie")
    wycofaj_zmiane(k, WycofajZmiane(zmiana_id=zmiana_id, powod="Pomyłka."))
    assert usluga_zapisy.ustawienie_na(k, "firma.nazwa", ZMIANA_10_03) == "Firma testowa"


def test_zamkniety_okres_zmiana_vat_oddaje_kod_silnika(tmp_path: Path) -> None:
    # Zmianę profilu VAT silnik blokuje w zamkniętym okresie, a ta odmowa przechodzi do wołającego bez zmian.
    k = _kontekst_profilu(tmp_path)
    _zamknij_vat(k, date(2026, 3, 1), date(2026, 5, 31))
    with pytest.raises(Odmowa) as blad:
        zmien_profil_vat(
            k,
            ZmienVat(
                od=date(2026, 4, 1),
                status=StatusRejestracji.ZWOLNIONY,
                czestotliwosc=None,
                metoda_kasowa=None,
                podstawa="zwolnienie",
            ),
        )
    assert blad.value.kod == "baza.okno_w_zamknietym_okresie"
