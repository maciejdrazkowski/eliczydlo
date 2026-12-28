"""Wpłata zaliczki PIT z datą po złożeniu zeznania: bramka ją przyjmuje, a lista zaległości zdejmuje zaległość.

Podstawa: art. 44 ust. 6 ustawy o PIT (zaliczka za ostatni miesiąc roku płatna do 20 stycznia następnego roku,
bez wyjątku po złożeniu zeznania) i art. 45 ust. 1 (zeznanie złożone przed 15 lutego uznaje się za złożone
15 lutego: wpływa to na termin zaległości i odsetek, a nie na to, czy wpłata z datą po złożeniu wchodzi do pliku).

Liczby policzone ręcznie, liniowy PIT 19 %, bez kosztów i bez składki zdrowotnej:
- przychód 50 000 zł w grudniu 2026 r. (albo w listopadzie w teście listopadowym);
- zaliczka 50 000 × 19 % = 9 500 zł, za grudzień termin 20.01.2027 (środa), za listopad 21.12.2026
  (20.12.2026 to niedziela);
- zeznanie złożone 11.01.2027 (poniedziałek) z podatkiem 9 500 zł albo 11 000 zł, plik zapisany przez program;
- termin zeznania 30.04.2027 (piątek), dopłata z zeznania na liście od 1.05.2027.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty, zeznanie_plik
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie: sqlite3.Connection = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _przygotuj_rok(conn: sqlite3.Connection, miesiac: str, data_zdarzenia: date, przychod: str) -> None:
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob=None,
        wczesniejsza_dzialalnosc=None,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(przychod),
        nip_pracodawcow=[],
    )


def _zeznanie_zlozone(conn: sqlite3.Connection, podatek: str) -> None:
    # Plik PIT-36L za 2026 z podatkiem należnym, złożony 11.01.2027.
    zeznanie_plik.zapisz(
        conn,
        rodzaj="PIT-36L",
        rok=2026,
        cel_zlozenia=1,
        sha256="c" * 64,
        zobowiazanie=Decimal(podatek),
        zaliczki_nie_przez_podatnika=Decimal("0"),
    )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-01-11",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
        sha256_pliku="c" * 64,
    )


def _zapisz_wplate(cfg: Konfiguracja, conn: sqlite3.Connection, rodzaj: str, data_tekst: str, okres: str, kwota: str) -> int:
    return uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy("wpłata z testu zaliczki po złożeniu"),
        rodzaj=rodzaj,
        data_tekst=data_tekst,
        okres=okres,
        kwota_tekst=kwota,
    )


def _polecenie(pozycja: uslugi_zaleglosci.Zaleglosc) -> tuple[str, str]:
    """Rodzaj i okres z polecenia, które lista podaje jako naprawę. Test wykonuje to, co lista napisała."""
    rodzaj = re.search(r"--rodzaj (\S+)", pozycja.naprawa)
    okres = re.search(r"--okres (\S+)", pozycja.naprawa)
    assert rodzaj is not None and okres is not None, pozycja.naprawa
    return rodzaj.group(1), okres.group(1)


def _wykonaj(cfg: Konfiguracja, conn: sqlite3.Connection, pozycja: uslugi_zaleglosci.Zaleglosc, data_tekst: str) -> int:
    rodzaj, okres = _polecenie(pozycja)
    kwota = f"{pozycja.brakuje:.2f}".replace(".", ",")
    return _zapisz_wplate(cfg, conn, rodzaj, data_tekst, okres, kwota)


def _zaliczki(wynik: uslugi_zaleglosci.Zaleglosci, okres: str | None = None) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [
        p
        for p in wynik.pozycje
        if p.obowiazek.startswith("Zaliczka PIT") and (okres is None or p.okres == okres)
    ]


def _doplata(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]


def test_wplata_z_data_przed_zlozeniem_odmawia_i_nie_zostawia_wiersza(tmp_path, conn):
    """Zeznanie złożone 11.01.2027. Wpłata zaliczki za grudzień z datą 10.01.2027 zmieniłaby złożony plik,
    więc odmowa z kodem bramki i brak wiersza w `wplata`."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "9500")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_PIT, "2027-01-10", "2026-12", "9500,00")
    assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-36L za 2026" in str(odmowa.value)
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT) == []


def test_zeznanie_w_styczniu_z_zaplata_zdejmuje_zaliczke_za_grudzien(tmp_path, conn):
    """Zaliczka za grudzień 9 500 zł, termin 20.01.2027, niezapłacona w terminie. Zeznanie 11.01.2027 z podatkiem
    9 500 zł. Przed 15.02 zaległość to 9 500 zł. Wpłata 9 500 zł z datą 5.02.2027 (piątek) po złożeniu zdejmuje ją:
    9 500 − 9 500 = 0 zł. Po 15.02 zaliczka nie wraca, a dopłata z zeznania wynosi 9 500 − 9 500 = 0 zł.
    Plik zeznania po wpłacie jest ten sam."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "9500")
    plik_przed = zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj="PIT-36L", rok=2026)
    assert plik_przed is not None and plik_przed.podatek == Decimal("9500")

    zaliczka = _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 1)), "2026-12")
    assert [(p.termin, p.brakuje) for p in zaliczka] == [(date(2027, 1, 20), Decimal("9500"))]
    assert _polecenie(zaliczka[0]) == ("zaliczka_pit", "2026-12")

    _wykonaj(cfg, conn, zaliczka[0], "2027-02-05")
    wplacone = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)
    assert [(w.data_wplaty, w.kwota) for w in wplacone] == [(date(2027, 2, 5), Decimal("9500"))]

    assert _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 6)), "2026-12") == []
    po_zeznaniu = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 3))
    assert _zaliczki(po_zeznaniu) == []
    assert _doplata(po_zeznaniu) == []
    assert zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj="PIT-36L", rok=2026) == plik_przed


def test_zeznanie_w_styczniu_bez_zaplaty_liczy_zaliczke_w_dopłacie_raz(tmp_path, conn):
    """Zeznanie 11.01.2027 z podatkiem 11 000 zł, zaliczka za grudzień 9 500 zł niezapłacona. Przed 15.02 zaległość
    to zaliczka 9 500 zł. Po 15.02 zaliczka wchodzi do należności z zeznania, a nie dodaje się drugi raz:
    dopłata 11 000 − 0 = 11 000 zł, termin 30.04.2027. Wpłata dopłaty 11 000 zł z datą 3.05.2027 zdejmuje ją
    w całości i nie zmienia pliku zeznania."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "11000")
    plik_przed = zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj="PIT-36L", rok=2026)
    assert plik_przed is not None and plik_przed.podatek == Decimal("11000")

    zaliczka = _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 1)), "2026-12")
    assert [p.brakuje for p in zaliczka] == [Decimal("9500")]
    assert _polecenie(zaliczka[0]) == ("zaliczka_pit", "2026-12")

    doplata = _doplata(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 3)))
    assert [(p.termin, p.brakuje) for p in doplata] == [(date(2027, 4, 30), Decimal("11000"))]
    assert _polecenie(doplata[0]) == ("doplata_z_zeznania", "2026-12")

    _wykonaj(cfg, conn, doplata[0], "2027-05-03")
    assert _doplata(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 4))) == []
    assert zeznanie_plik.zobowiazanie_zlozonego(conn, rodzaj="PIT-36L", rok=2026) == plik_przed


def test_zaliczka_za_listopad_zaplacona_po_zlozeniu_zdejmuje_zaleglosc(tmp_path, conn):
    """Zaliczka za listopad 2026: 50 000 × 19 % = 9 500 zł, termin 21.12.2026. Zeznanie 11.01.2027 z podatkiem
    9 500 zł. Wpłata z datą 5.01.2027, przed złożeniem, jest odmawiana i nie zostawia wiersza. Wpłata z datą
    25.01.2027 (poniedziałek) po złożeniu zdejmuje zaległość: 9 500 − 9 500 = 0 zł."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-11", date(2026, 11, 10), "50000")
    _zeznanie_zlozone(conn, "9500")

    zaliczka = _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 25)), "2026-11")
    assert [(p.termin, p.brakuje) for p in zaliczka] == [(date(2026, 12, 21), Decimal("9500"))]
    assert _polecenie(zaliczka[0]) == ("zaliczka_pit", "2026-11")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _wykonaj(cfg, conn, zaliczka[0], "2027-01-05")
    assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT) == []

    _wykonaj(cfg, conn, zaliczka[0], "2027-01-25")
    assert _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 26)), "2026-11") == []


@pytest.mark.parametrize(
    ("dzien", "dzisiaj"),
    [(date(2027, 2, 14), date(2027, 2, 14)), (date(2027, 2, 15), date(2027, 2, 15))],
)
def test_wplata_w_dniu_14_i_15_lutego_zdejmuje_zaliczke(tmp_path, conn, dzien, dzisiaj):
    """Granica art. 45 ust. 1. Do 14.02 zaległość liczy się jak bez zeznania, od 15.02 jako należność z zeznania.
    Wpłata 9 500 zł z datą tego dnia (po złożeniu 11.01.2027) zdejmuje zaliczkę w obu przypadkach, bez drugiego
    naliczenia: zaległość 0 zł, dopłata 9 500 − 9 500 = 0 zł."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "9500")
    zaliczka = _zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 1)), "2026-12")
    assert [p.brakuje for p in zaliczka] == [Decimal("9500")]

    _wykonaj(cfg, conn, zaliczka[0], dzien.isoformat())
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj)
    assert _zaliczki(wynik) == []
    assert _doplata(wynik) == []


def test_wplata_z_dnia_zlozenia_nie_da_sie_usunac_a_nowa_z_tego_dnia_przechodzi(tmp_path, conn):
    """Wpłata 1 000 zł z 11.01.2027 jest w rejestrze, a zeznanie PIT-28 za 2026 składa się tego samego dnia. Wpłata
    mogła wejść do pliku, więc usunięcie jest odmawiane i wiersz zostaje. Nowa wpłata 500 zł z datą 11.01.2027,
    wpisana po złożeniu, przechodzi, a potem też nie da się jej usunąć."""
    cfg = _cfg(tmp_path)
    pierwsza = _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-01-11", "2026-11", "1000,00")
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-28",
        zlozono="2027-01-11",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    druga = _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-01-11", "2026-12", "500,00")

    for id_wplaty in (pierwsza, druga):
        with pytest.raises(NieprawidloweDaneError) as odmowa:
            uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst_testowy("usunięcie z dnia złożenia"))
        assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    zapisane = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU)
    assert sorted((w.id, w.kwota) for w in zapisane) == [(pierwsza, Decimal("1000")), (druga, Decimal("500"))]


def test_po_korekcie_zeznania_liczy_sie_ostatnie_zlozenie(tmp_path, conn):
    """PIT-28 za 2026 złożony 11.01.2027 i skorygowany 10.03.2027. Korekta mogła objąć wpłatę z 25.01.2027, więc
    wpłata z tą datą jest odmawiana i nie zostawia wiersza. Wpłata z datą 11.03.2027, po korekcie, jest przyjęta."""
    cfg = _cfg(tmp_path)
    for zlozono in ("2027-01-11", "2027-03-10"):
        zlozenia_model.zapisz(
            conn,
            kanal="inny",
            rodzaj="PIT-28",
            zlozono=zlozono,
            status="przyjete",
            zrodlo="recznie",
            okres="2026",
        )
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-01-25", "2026-11", "1000,00")
    assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU) == []

    wplata_id = _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-03-11", "2026-11", "1000,00")
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU)] == [wplata_id]


def test_zaliczka_ryczaltu_przy_zlozonym_pit28_odmawia_przed_zlozeniem_a_po_przyjmuje(tmp_path, conn):
    """PIT-28 za 2026 złożony 11.01.2027 liczy zaliczki ryczałtu. Zaliczka za listopad z datą 5.01.2027 zmieniłaby
    złożony PIT-28: odmowa i brak wiersza. Z datą 25.01.2027 jest po złożeniu i zostaje przyjęta."""
    cfg = _cfg(tmp_path)
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-28",
        zlozono="2027-01-11",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-01-05", "2026-11", "1000,00")
    assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-28 za 2026" in str(odmowa.value)
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU) == []

    wplata_id = _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU, "2027-01-25", "2026-11", "1000,00")
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU)] == [wplata_id]


def test_wplata_przed_zlozeniem_bez_potwierdzenia_odmawia_bez_rady_zmiany_daty(tmp_path, conn):
    """PIT-36L za 2026 z podatkiem 9 500 zł (50 000 zł x 19 %) złożony 11.01.2027. Zaliczka za grudzień 9 500,00 zł
    z datą 10.01.2027 jest przed złożeniem: bez potwierdzenia odmowa z kodem. Komunikat nie radzi zmiany daty wpłaty,
    tylko podaje flagę potwierdzenia, a wiersz nie powstaje."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "9500")

    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _zapisz_wplate(cfg, conn, wplaty.RODZAJ_ZALICZKA_PIT, "2027-01-10", "2026-12", "9500,00")
    assert odmowa.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-36L za 2026" in str(odmowa.value)
    assert "wpisz datę wpłaty" not in str(odmowa.value)
    assert "--zlozone-bez-tej-wplaty" in str(odmowa.value)
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT) == []


def test_wplata_przed_zlozeniem_z_potwierdzeniem_zapisuje_prawdziwa_date_i_ostrzega(tmp_path, conn):
    """Ta sama wpłata 9 500,00 zł z datą 10.01.2027, tym razem po potwierdzeniu. Zapisuje się jeden wiersz z
    prawdziwą datą, zdanie przypomina o korekcie i o tym, że wpłaty nie da się potem usunąć, a wpis
    `wplata_zapisana` ma klucz `zlozone_bez_tej_wplaty`."""
    cfg = _cfg(tmp_path)
    _przygotuj_rok(conn, "2026-12", date(2026, 12, 10), "50000")
    _zeznanie_zlozone(conn, "9500")

    wynik = uslugi_podatki.zapisz_wplate_i_tytul(
        cfg,
        conn,
        kontekst=kontekst_testowy("wpłata po potwierdzeniu, przed złożeniem"),
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_tekst="2027-01-10",
        okres="2026-12",
        kwota_tekst="9500,00",
        zlozone_bez_tej_wplaty=True,
    )
    conn.commit()

    wiersze = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)
    assert [(w.data_wplaty, w.kwota) for w in wiersze] == [(date(2027, 1, 10), Decimal("9500.00"))]
    assert "korekt" in wynik.zdanie and "Tej wpłaty nie da się potem usunąć" in wynik.zdanie
    dane_po = conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana'").fetchone()[0]
    assert json.loads(dane_po)["zlozone_bez_tej_wplaty"] is True
