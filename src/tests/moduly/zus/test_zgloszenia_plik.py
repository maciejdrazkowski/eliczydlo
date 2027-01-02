"""Plik zgłoszenia ZUA, ZZA i ZWUA (N07-2-6). Budowę XML z `place` zastępuje atrapa, która zapamiętuje dane."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place import usluga_zgloszenia as place_zgloszenie
from eliczydlo.moduly.place.dane_kedu_zgloszenia import AdresZgloszenia, DaneDoZus, DaneZgloszeniaKedu
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu, ZapiszStatus
from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_zgloszenia_plik
from eliczydlo.moduly.zus.dane_kartoteka import PodstawaZdrowotnej, Skladka, ZapiszOkres, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_zgloszenia import PlikZgloszenia, RodzajDokumentu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE)


class _Firma:
    nip = "5260250274"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "plik.sqlite")
    przepisy = wczytaj()
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR)
    conn.close()


def _atrapy(monkeypatch: pytest.MonkeyPatch) -> list[DaneZgloszeniaKedu]:
    # Budowa XML i dane firmy należą do `place`, więc tu zapamiętujemy, co dostała usługa pliku.
    zapamietane: list[DaneZgloszeniaKedu] = []

    def buduj(k: Kontekst, dane: DaneZgloszeniaKedu) -> bytes:
        zapamietane.append(dane)
        return b"<ZUSZUA/>"

    def dane_do_zus(k: Kontekst, osoba_id: int) -> DaneDoZus:
        adres = AdresZgloszenia("00-001", "Warszawa", None, None, "1", None, None)
        return DaneDoZus(
            osoba_id=osoba_id,
            nazwisko_rodowe="Testowa",
            obywatelstwo="PL",
            kod_zawodu="123",
            kod_nfz="1",
            zameldowanie=adres,
            korespondencja=None,
            brakuje=(),
        )

    monkeypatch.setattr(place_zgloszenie, "buduj_zgloszenie", buduj)
    monkeypatch.setattr(place_zgloszenie, "dane_do_zus", dane_do_zus)
    monkeypatch.setattr(usluga_firma, "dane_firmy", lambda k, dzien: _Firma())
    return zapamietane


def _wlasciciel(k: Kontekst, *, z_emerytura: bool) -> int:
    osoba = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel="85030700009",
            data_urodzenia=None,
            kobieta=False,
            nip="5260250274",
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    if z_emerytura:
        place_osoba.zapisz_status(
            k,
            ZapiszStatus(
                osoba_id=osoba,
                rodzaj=RodzajStatusu.EMERYTURA_RENTA,
                od=date(2026, 1, 1),
                do=None,
                wartosc="1",
                podstawa="Oświadczenie osoby",
            ),
        )
    return osoba


def _okres(k: Kontekst, osoba_id: int, od: date) -> None:
    p = ZapiszOkres(
        id=None,
        osoba_id=osoba_id,
        kod_tytulu="0510",
        od=od,
        do=None,
        zgloszono=None,
        zakres=ZAKRES_SPOLECZNY,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    usluga_kartoteka.zapisz_okres(replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad)), p)


def test_plik_bez_prawa_do_swiadczenia_to_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _atrapy(monkeypatch)
    osoba = _wlasciciel(k, z_emerytura=False)
    _okres(k, osoba, date(2026, 1, 1))
    with pytest.raises(Odmowa) as blad:
        usluga_zgloszenia_plik.plik_zgloszenia(
            k, PlikZgloszenia(osoba_id=osoba, rodzaj=RodzajDokumentu.ZUA, zdarzenie=date(2026, 1, 1), przyczyna=None)
        )
    assert blad.value.kod == "zus.brak_prawa_do_swiadczenia"
    assert blad.value.pole == "osoba_id"


def test_zwua_bez_przyczyny_to_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _atrapy(monkeypatch)
    osoba = _wlasciciel(k, z_emerytura=True)
    _okres(k, osoba, date(2026, 1, 1))
    with pytest.raises(Odmowa) as blad:
        usluga_zgloszenia_plik.plik_zgloszenia(
            k,
            PlikZgloszenia(
                osoba_id=osoba, rodzaj=RodzajDokumentu.ZWUA, zdarzenie=date(2026, 12, 31), przyczyna=None
            ),
        )
    assert blad.value.kod == "zus.brak_przyczyny_wyrejestrowania"
    assert blad.value.pole == "przyczyna"


def test_kod_tytulu_pliku_zua_ma_cztery_cyfry_okresu_i_dwie_statusu(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    zapamietane = _atrapy(monkeypatch)
    osoba = _wlasciciel(k, z_emerytura=True)
    _okres(k, osoba, date(2026, 1, 1))
    usluga_zgloszenia_plik.plik_zgloszenia(
        k, PlikZgloszenia(osoba_id=osoba, rodzaj=RodzajDokumentu.ZUA, zdarzenie=date(2026, 1, 1), przyczyna=None)
    )
    assert len(zapamietane) == 1
    # Cztery cyfry okresu to 0510. Prawo to status 1, a brak statusu niepełnosprawności daje 0.
    assert zapamietane[0].kod_tytulu == "051010"
