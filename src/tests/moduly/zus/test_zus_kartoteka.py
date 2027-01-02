"""Kartoteka składek właściciela na bazie z migracjami: odmowy, poprawka, wycofane wiersze, spółka cywilna (WS-01 do WS-06) i okna wspólników.

Zegar stoi na 2.01.2027. Dane są fikcyjne. Oczekiwane wartości są z przykładów N07 i z opisu okien wspólników, a nie z funkcji testowanych.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import zapisz_wplate
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_kartoteka import (
    PodstawaZdrowotnej,
    RodzajWspolnika,
    Skladka,
    TytulSkladek,
    WybierzTytul,
    ZakonczOkres,
    ZapiszOkres,
    ZapiszOkresWspolnika,
    ZmianaPodstawy,
)
from eliczydlo.moduly.zus.usluga_zaplata import miesiace_rozliczone
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
PESEL_WSPOLPRACUJACEJ = "44051401458"
PESEL_PRACOWNIKA = "02070803628"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
OD = date(2026, 1, 1)
ZAKRES_PELNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE)
# Zgłoszenie przed początkiem okresu mieści się w terminie, więc chorobowe zaczyna się od pierwszego dnia.
ZGLOSZONO_W_TERMINIE = date(2025, 12, 30)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "kartoteka.sqlite")
    # Kod tytułu i termin chorobowego czyta się z prawdziwych przepisów, a testowe przepisy ich nie mają.
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR)
    conn.close()


def _w_firmie(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _osoba(k: Kontekst, imie: str, pesel: str, rola: Rola, *, nip: str | None = None) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=nip,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _osoba_bez_kontroli(conn: sqlite3.Connection, imie: str) -> int:
    # Zapis osoby przepuszcza tylko jednego właściciela w JDG. Wspólnik spółki cywilnej i druga osoba
    # z rolą właściciela wchodzą więc wprost do tabeli, a odmowy pilnuje kartoteka.
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, kobieta, utworzono) "
        "VALUES (?, 'Testowa', 'wlasciciel', '1980-05-01', 0, '2026-01-01T00:00:00.000Z')",
        (imie,),
    )
    return int(kursor.lastrowid or 0)


def _wspolnik(
    conn: sqlite3.Connection, osoba_id: int, nazwa: str, licznik: int, mianownik: int, od: date, do: date | None
) -> None:
    # Zapis wspólnika nie ma funkcji usługi, której test mógłby użyć, więc okno wstawia się wprost.
    conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, "do", utworzono, osoba_id) '
        "VALUES (?, ?, ?, 'SKALA', ?, ?, '2026-01-01T00:00:00.000Z', ?)",
        (nazwa, licznik, mianownik, od.isoformat(), None if do is None else do.isoformat(), osoba_id),
    )


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _okres(
    osoba_id: int,
    *,
    id_okresu: int | None = None,
    kod_tytulu: str = "0510",
    od: date = OD,
    do: date | None = None,
    zgloszono: date | None = ZGLOSZONO_W_TERMINIE,
    zakres: tuple[Skladka, ...] = ZAKRES_SPOLECZNY,
    zmiana_podstawy: ZmianaPodstawy = ZmianaPodstawy.BEZ_ZMIAN,
    podstawa_deklarowana: Decimal | None = None,
    rezygnacja_z_ulgi: bool = False,
    wspolpracuje_z: int | None = None,
) -> ZapiszOkres:
    return ZapiszOkres(
        id=id_okresu,
        osoba_id=osoba_id,
        kod_tytulu=kod_tytulu,
        od=od,
        do=do,
        zgloszono=zgloszono,
        zakres=zakres,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=zmiana_podstawy,
        podstawa_deklarowana=podstawa_deklarowana,
        rezygnacja_z_ulgi=rezygnacja_z_ulgi,
        wspolpracuje_z=wspolpracuje_z,
    )


def _zapisz_okres(k: Kontekst, p: ZapiszOkres) -> int:
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    return usluga_kartoteka.zapisz_okres(_potwierdzony(k, podglad), p).id


def _odmowa(k: Kontekst, p: ZapiszOkres) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_okres(k, p)
    return blad.value


def _wspolnik_zoo(osoba_id: int, *, trwa: bool = True, do: date | None = None) -> ZapiszOkresWspolnika:
    return ZapiszOkresWspolnika(
        id=None,
        osoba_id=osoba_id,
        rodzaj=RodzajWspolnika.JEDNOOSOBOWA_ZOO,
        kod_tytulu="0510",
        od=OD,
        do=do,
        trwa=trwa,
        zgloszono=ZGLOSZONO_W_TERMINIE,
        chorobowa=False,
        wniosek_er=None,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )


def _zapisz_wspolnika(k: Kontekst, p: ZapiszOkresWspolnika) -> int:
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    return usluga_kartoteka.zapisz_okres_wspolnika(_potwierdzony(k, podglad), p).id


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    k = _w_firmie(k, JDG)
    wlasciciel = _osoba(k, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    return k, wlasciciel


def _spolka_ws(k: Kontekst) -> tuple[Kontekst, int, int, int]:
    # Przypadki WS-01 do WS-06: dwaj wspólnicy A i B od 1.01.2026 i osoba współpracująca C.
    k = _w_firmie(k, JDG)
    anna = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    bartosz = _osoba_bez_kontroli(k.conn, "Bartosz")
    celina = _osoba(k, "Celina", PESEL_WSPOLPRACUJACEJ, Rola.OSOBA_WSPOLPRACUJACA)
    _wspolnik(k.conn, anna, "Anna", 1, 2, OD, None)
    _wspolnik(k.conn, bartosz, "Bartosz", 1, 2, OD, None)
    return _w_firmie(k, SPOLKA_CYWILNA), anna, bartosz, celina


def _spolka_okna(k: Kontekst) -> tuple[Kontekst, int, int, int, int]:
    # Anna odeszła 10.03, Dawid wszedł 15.03 i został do 31.05, a Ewa zmieniła udział 15.06 (dwa okna, jedna osoba).
    k = _w_firmie(k, JDG)
    anna = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    dawid = _osoba_bez_kontroli(k.conn, "Dawid")
    ewa = _osoba_bez_kontroli(k.conn, "Ewa")
    celina = _osoba(k, "Celina", PESEL_WSPOLPRACUJACEJ, Rola.OSOBA_WSPOLPRACUJACA)
    _wspolnik(k.conn, anna, "Anna", 1, 3, OD, date(2026, 3, 10))
    _wspolnik(k.conn, dawid, "Dawid", 1, 3, date(2026, 3, 15), date(2026, 5, 31))
    _wspolnik(k.conn, ewa, "Ewa", 1, 2, OD, date(2026, 6, 14))
    _wspolnik(k.conn, ewa, "Ewa", 1, 3, date(2026, 6, 15), None)
    return _w_firmie(k, SPOLKA_CYWILNA), anna, dawid, ewa, celina


def test_zapis_okresu_wlasciciela_zapisuje_zakres(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    okres_id = _zapisz_okres(k, _okres(wlasciciel, zakres=ZAKRES_PELNY))
    okresy = usluga_kartoteka.okresy(k, wlasciciel, Okres(OD, OD))
    assert [okres.id for okres in okresy] == [okres_id]
    assert okresy[0].zakres == ZAKRES_PELNY


def test_brak_osoby_jest_odmowa(k: Kontekst) -> None:
    assert _odmowa(k, _okres(999)).kod == "zus.brak_osoby"


def test_zly_kod_tytulu_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    assert _odmowa(k, _okres(wlasciciel, kod_tytulu="05a0")).kod == "zus.kod_tytulu"
    assert _odmowa(k, _okres(wlasciciel, kod_tytulu="9999")).kod == "zus.kod_tytulu"


def test_chorobowe_bez_zgloszenia_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    blad = _odmowa(k, _okres(wlasciciel, zakres=ZAKRES_PELNY, zgloszono=None))
    assert blad.kod == "zus.brak_dnia_zgloszenia"
    assert blad.pole == "zgloszono"


def test_chorobowe_po_terminie_zaczyna_sie_od_zgloszenia(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    blad = _odmowa(
        k,
        _okres(wlasciciel, od=date(2026, 12, 1), zakres=ZAKRES_PELNY, zgloszono=date(2027, 1, 20)),
    )
    assert blad.kod == "zus.chorobowe_przed_zgloszeniem"
    assert "20.01.2027" in blad.komunikat


def test_rezygnacja_z_ulgi_przed_zgloszeniem_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    blad = _odmowa(
        k,
        _okres(wlasciciel, od=date(2027, 1, 5), zgloszono=date(2027, 1, 10), rezygnacja_z_ulgi=True),
    )
    assert blad.kod == "zus.objecie_przed_zgloszeniem"
    assert blad.pole == "od"


def test_nakladajacy_sie_okres_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _zapisz_okres(k, _okres(wlasciciel, do=date(2026, 6, 30)))
    blad = _odmowa(k, _okres(wlasciciel, od=date(2026, 6, 1), do=date(2026, 12, 31)))
    assert blad.kod == "zus.okres_nachodzi"


def test_drugi_wlasciciel_jdg_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _zapisz_okres(k, _okres(wlasciciel))
    drugi = _osoba_bez_kontroli(k.conn, "Druga")
    assert _odmowa(k, _okres(drugi)).kod == "zus.drugi_wlasciciel"


def test_wspolnik_bez_konca_okresu_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    k = _w_firmie(k, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, _wspolnik_zoo(wlasciciel, trwa=False, do=None))
    assert blad.value.kod == "zus.wspolnik_koniec_okresu"
    with pytest.raises(Odmowa) as blad_obu:
        usluga_kartoteka.podglad_zapisz_okres_wspolnika(
            k, _wspolnik_zoo(wlasciciel, trwa=True, do=date(2026, 12, 31))
        )
    assert blad_obu.value.kod == "zus.wspolnik_koniec_okresu"


def test_wspolnik_jednoosobowej_zoo_przyjmuje_kod_0543_od_2027(k: Kontekst) -> None:
    # Kod 0543 (wspólnik jednoosobowej spółki z o.o., załącznik nr 24 do DU/2026/518) był poza wykazem, więc zapis odmawiał kodu.
    k, wlasciciel = _jdg(k)
    k = _w_firmie(k, SPOLKA_ZOO)
    wspolnik = replace(_wspolnik_zoo(wlasciciel), kod_tytulu="0543", od=date(2027, 1, 1))
    assert _zapisz_wspolnika(k, wspolnik) > 0


def _wplac_spolecznych(k: Kontekst, osoba_id: int, miesiace: tuple[str, ...]) -> None:
    for okres in miesiace:
        zapisz_wplate(
            k,
            NowaWplata(
                rodzaj=RodzajWplaty.ZUS_SPOLECZNE.value,
                data=date(2026, 2, 10),
                okres=okres,
                kwota=Decimal("1000.00"),
                osoba_id=osoba_id,
            ),
        )


def test_zmiana_okresu_wspolnika_sprawdza_miesiace_starego_okresu(k: Kontekst) -> None:
    # Wspólnik od 1.01.2026 ma wpłaty za 01-05.2026. Poprawka od 1.06.2026 musi je wskazać do korekty.
    k = _w_firmie(k, SPOLKA_ZOO)
    wspolnik = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WSPOLNIK)
    okres_id = _zapisz_wspolnika(k, _wspolnik_zoo(wspolnik))
    _wplac_spolecznych(k, wspolnik, ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05"))
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(
        k, replace(_wspolnik_zoo(wspolnik), id=okres_id, od=date(2026, 6, 1))
    )
    assert podglad.do_korekty == tuple(Okres.miesiac(2026, miesiac) for miesiac in range(1, 6))
    assert podglad.uwagi == ("Za ten miesiąc trzeba złożyć korektę DRA w 7 dni.",)


def test_zmiana_osoby_wspolnika_sprawdza_miesiace_poprzedniej_osoby(k: Kontekst) -> None:
    # Okres przepisany z Anny na Bartosza nie może zgubić miesięcy, które Anna ma opłacone przed zmianą.
    k = _w_firmie(k, SPOLKA_CYWILNA)
    anna = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WSPOLNIK)
    bartosz = _osoba(k, "Bartosz", PESEL_WSPOLPRACUJACEJ, Rola.WSPOLNIK)
    okres_id = _zapisz_wspolnika(k, _wspolnik_zoo(anna))
    _wplac_spolecznych(k, anna, ("2026-01", "2026-02"))
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(
        k, replace(_wspolnik_zoo(bartosz), id=okres_id)
    )
    assert podglad.do_korekty == (Okres.miesiac(2026, 1), Okres.miesiac(2026, 2))


# W2: okres sprzed najstarszego tekstu przepisów zapisuje się z uwagą, a dla dni objętych przepisem nic się nie zmienia.


def test_okres_sprzed_reguly_chorobowego_zapisuje_sie_z_uwaga(k: Kontekst) -> None:
    # Firma działa od 1.03.2019. Chorobowe nie ma reguły sprzed 3.04.2024, więc terminu nie sprawdza się, tylko mówi o tym uwaga.
    k, wlasciciel = _jdg(k)
    okres = _okres(wlasciciel, od=date(2019, 3, 1), zgloszono=date(2019, 3, 1), zakres=ZAKRES_PELNY)
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, okres)
    assert podglad.uwagi == (
        "Dla 1.03.2019 program nie sprawdza terminu zgłoszenia ani początku chorobowego, bo nie ma tekstu przepisu na ten dzień. "
        "Najstarszy tekst w programie jest z 3.04.2024.",
    )
    assert _zapisz_okres(k, okres) > 0


def test_okres_od_2019_bez_konca_zostaje_i_liczy_styczen_2027(k: Kontekst) -> None:
    # Okres od 1.03.2019 bez końca zapisuje się, a styczeń 2027 z wpłatą liczy się przy nim jak zwykle.
    k, wlasciciel = _jdg(k)
    okres_id = _zapisz_okres(k, _okres(wlasciciel, od=date(2019, 3, 1), zgloszono=date(2019, 3, 1), zakres=ZAKRES_PELNY))
    _wplac_spolecznych(k, wlasciciel, ("2027-01",))
    styczen = Okres.miesiac(2027, 1)
    assert [okres.id for okres in usluga_kartoteka.okresy(k, wlasciciel, styczen)] == [okres_id]
    assert miesiace_rozliczone(k, wlasciciel, styczen) == (styczen,)


def test_kod_sprzed_wykazu_zapisuje_sie_tak_jak_podano(k: Kontekst) -> None:
    # Wykaz kodów zaczyna się 9.01.2025, więc dla okresu zamkniętego w 2023 program nie zna nazwy kodu 0570. Kod zostaje bez zmiany.
    k, wlasciciel = _jdg(k)
    okres = _okres(wlasciciel, od=date(2022, 1, 1), do=date(2023, 12, 31), kod_tytulu="0570", zakres=ZAKRES_SPOLECZNY)
    assert usluga_kartoteka.podglad_zapisz_okres(k, okres).uwagi == (
        "Wykazu kodów tytułu z dnia 31.12.2023 program nie ma, więc kod 0570 zapisano tak, jak podano, bez sprawdzenia nazwy.",
    )
    okres_id = _zapisz_okres(k, okres)
    zapisane = usluga_kartoteka.okresy(k, wlasciciel, Okres(date(2022, 1, 1), date(2023, 12, 31)))
    assert [(zapisany.id, zapisany.kod_tytulu) for zapisany in zapisane] == [(okres_id, "0570")]


def test_bledny_kod_dnia_objetego_wykazem_jest_odmowa(k: Kontekst) -> None:
    # Od 9.01.2025 wykaz istnieje, więc kod 9999 spoza niego to nadal odmowa.
    k, wlasciciel = _jdg(k)
    blad = _odmowa(k, _okres(wlasciciel, od=date(2025, 3, 1), do=date(2025, 12, 31), kod_tytulu="9999"))
    assert blad.kod == "zus.kod_tytulu"


def test_wspolnik_z_chorobowym_sprzed_reguly_zapisuje_sie_z_uwaga(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    k = _w_firmie(k, SPOLKA_ZOO)
    wspolnik = replace(
        _wspolnik_zoo(wlasciciel),
        od=date(2019, 3, 1),
        chorobowa=True,
        zgloszono=date(2019, 3, 1),
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, wspolnik)
    assert len(podglad.uwagi) == 1
    assert podglad.uwagi[0].startswith("Dla 1.03.2019 program nie sprawdza terminu zgłoszenia")
    assert _zapisz_wspolnika(k, wspolnik) > 0


def test_podstawa_kwota_bez_wartosci_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    blad = _odmowa(k, _okres(wlasciciel, zmiana_podstawy=ZmianaPodstawy.KWOTA, podstawa_deklarowana=None))
    assert blad.kod == "zus.podstawa_brak_kwoty"


def test_zmiana_tytulu_od_srodka_miesiaca_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    k = _w_firmie(k, SPOLKA_ZOO)
    okres_id = _zapisz_wspolnika(k, _wspolnik_zoo(wlasciciel))
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_wybierz_tytul(
            k, WybierzTytul(okres_wspolnika_id=okres_id, od=date(2026, 3, 15), tytul=TytulSkladek.JDG)
        )
    assert blad.value.kod == "zus.miesiac_od_pierwszego"


def test_poprawka_wiersza_zmienia_zakres(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    okres_id = _zapisz_okres(k, _okres(wlasciciel, zakres=(Skladka.EMERYTALNE,)))
    _zapisz_okres(k, _okres(wlasciciel, id_okresu=okres_id, zakres=ZAKRES_SPOLECZNY))
    okresy = usluga_kartoteka.okresy(k, wlasciciel, Okres(OD, OD))
    assert [okres.id for okres in okresy] == [okres_id]
    assert okresy[0].zakres == ZAKRES_SPOLECZNY


def test_wycofany_wiersz_nie_blokuje_nowego(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    k.conn.execute(
        'INSERT INTO okres_ubezpieczenia (osoba_id, kod_tytulu, od, "do", podstawa_zdrowotnej, wycofano, utworzono) '
        "VALUES (?, '0510', '2026-01-01', NULL, 'dochod', '2026-06-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
        (wlasciciel,),
    )
    assert _zapisz_okres(k, _okres(wlasciciel)) > 0


def test_dwa_tytuly_jednej_osoby_w_roznych_rodzajach_okresu(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _zapisz_okres(k, _okres(wlasciciel))
    k = _w_firmie(k, SPOLKA_ZOO)
    wspolnik = replace(_wspolnik_zoo(wlasciciel), rodzaj=RodzajWspolnika.SPOLKA_OSOBOWA, kod_tytulu="0590")
    assert _zapisz_wspolnika(k, wspolnik) > 0
    assert len(usluga_kartoteka.okresy_wspolnika(k, wlasciciel, Okres(OD, OD))) == 1
    assert len(usluga_kartoteka.okresy(k, wlasciciel, Okres(OD, OD))) == 1


def test_zakonczenie_okresu_zmienia_koniec(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    okres_id = _zapisz_okres(k, _okres(wlasciciel))
    p = ZakonczOkres(okres_id=okres_id, do=date(2026, 12, 31))
    podglad = usluga_kartoteka.podglad_zakoncz_okres(k, p)
    usluga_kartoteka.zakoncz_okres(_potwierdzony(k, podglad), p)
    assert usluga_kartoteka.okresy(k, wlasciciel, Okres(OD, OD))[0].do == date(2026, 12, 31)


def test_ws01_okres_wspolpracujacej_bez_wspolnika_jest_odmowa(k: Kontekst) -> None:
    k, _, _, celina = _spolka_ws(k)
    assert _odmowa(k, _okres(celina, zakres=ZAKRES_PELNY)).kod == "zus.brak_wspolnika_wspolpracujacej"


def test_ws02_wspolpracujacy_wskazuje_wspolnika(k: Kontekst) -> None:
    k, anna, bartosz, celina = _spolka_ws(k)
    _zapisz_okres(k, _okres(celina, zakres=ZAKRES_PELNY, wspolpracuje_z=bartosz))
    grudzien = Okres.miesiac(2026, 12)
    assert usluga_kartoteka.wspolpracujacy(k, anna, grudzien) == ()
    assert usluga_kartoteka.wspolpracujacy(k, bartosz, grudzien) == (celina,)


def test_ws05_zla_osoba_i_zbedne_wspolpracuje_z(k: Kontekst) -> None:
    k, anna, bartosz, celina = _spolka_ws(k)
    pracownik = _osoba(k, "Pracownik", PESEL_PRACOWNIKA, Rola.PRACOWNIK)
    assert _odmowa(k, _okres(celina, zakres=ZAKRES_PELNY, wspolpracuje_z=pracownik)).kod == (
        "zus.wspolpracuje_z_zla_osoba"
    )
    assert _odmowa(k, _okres(bartosz, zakres=ZAKRES_PELNY, wspolpracuje_z=anna)).kod == "zus.wspolpracuje_z_zbedne"


def test_ws06_przeniesiony_wiersz_bez_platnika_jest_odmowa(k: Kontekst) -> None:
    k, anna, _, celina = _spolka_ws(k)
    # Wiersz przeniesiony ze starego programu nie ma płatnika, więc wstawia się go bez usługi.
    k.conn.execute(
        'INSERT INTO okres_ubezpieczenia (osoba_id, kod_tytulu, od, "do", podstawa_zdrowotnej, utworzono) '
        "VALUES (?, '0511', '2026-01-01', NULL, 'dochod', '2026-01-01T00:00:00.000Z')",
        (celina,),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.wspolpracujacy(k, anna, Okres.miesiac(2026, 12))
    assert blad.value.kod == "zus.brak_wspolnika_wspolpracujacej"


def test_wspolnik_od_pietnastego_jest_platnikiem_gdy_okno_ma_wspolny_dzien(k: Kontekst) -> None:
    # Dawid wszedł 15.03, więc okres od 1.03 ma go we wspólnej części. Z trzema płatnikami wybór jest obowiązkowy.
    k, _, dawid, _, celina = _spolka_okna(k)
    marzec = _okres(celina, od=date(2026, 3, 1), do=date(2026, 3, 31))
    assert _odmowa(k, marzec).kod == "zus.brak_wspolnika_wspolpracujacej"
    _zapisz_okres(k, replace(marzec, wspolpracuje_z=dawid))
    assert usluga_kartoteka.okresy(k, celina, Okres.miesiac(2026, 3))[0].wspolpracuje_z_osoba_id == dawid


def test_wspolnik_ktory_odszedl_10_dnia_jest_platnikiem_tylko_do_tego_dnia(k: Kontekst) -> None:
    # Anna odeszła 10.03: dzień 10.03 to wspólna część okresu, a od 11.03 już nie jest płatnikiem.
    k, anna, _, _, celina = _spolka_okna(k)
    _zapisz_okres(k, _okres(celina, od=date(2026, 3, 10), do=date(2026, 3, 10), wspolpracuje_z=anna))
    blad = _odmowa(k, _okres(celina, od=date(2026, 3, 11), do=date(2026, 3, 31), wspolpracuje_z=anna))
    assert blad.kod == "zus.wspolpracuje_z_zla_osoba"


def test_dwa_okna_jednej_osoby_licza_sie_raz(k: Kontekst) -> None:
    # Ewa ma dwa okna w czerwcu, a Anna i Dawid nie mają w nim dnia. Gdyby Ewa liczyła się dwa razy, wybór nie byłby automatyczny.
    k, _, _, ewa, celina = _spolka_okna(k)
    _zapisz_okres(k, _okres(celina, od=date(2026, 6, 10), do=date(2026, 6, 20)))
    wpisany = usluga_kartoteka.okresy(k, celina, Okres(date(2026, 6, 10), date(2026, 6, 20)))[0]
    assert wpisany.wspolpracuje_z_osoba_id == ewa


def test_zmiana_udzialu_w_srodku_miesiaca_nie_dubluje_platnika(k: Kontekst) -> None:
    # Ewa zmienia udział 15.06. Okres od 14.06 do 16.06 dotyka obu jej okien, więc płatnik to ona jedna.
    k, _, _, ewa, celina = _spolka_okna(k)
    _zapisz_okres(k, _okres(celina, od=date(2026, 6, 14), do=date(2026, 6, 16)))
    wpisany = usluga_kartoteka.okresy(k, celina, Okres(date(2026, 6, 14), date(2026, 6, 16)))[0]
    assert wpisany.wspolpracuje_z_osoba_id == ewa
