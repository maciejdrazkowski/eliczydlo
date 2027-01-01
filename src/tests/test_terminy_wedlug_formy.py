"""Terminy roczne i wpłaty według formy opodatkowania: liniowy, skala, ryczałt.

Oczekiwane daty liczone ręcznie z przepisów. Zeznanie za rok R upływa 30 kwietnia R+1
(art. 45 ust. 1 ustawy o PIT, art. 21 ust. 2 pkt 2 ustawy o ryczałcie). 30.04.2028 to niedziela,
1.05.2028 to święto, więc upływa 2.05.2028 (wtorek). Wpłata miesięczna i kwartalna ryczałtu
upływa 20. dnia (art. 21 ust. 1 i 1a). 20.02.2027 i 20.03.2027 to soboty, więc przesuwają się na
22.02 i 22.03.2027; 20.04.2027 to wtorek. Oświadczenie o wyborze ryczałtu: art. 9 ust. 1 ustawy o ryczałcie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import zasiej_zbieg_tytulow


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(
    conn: sqlite3.Connection,
    *,
    od: date,
    do: date | None = None,
    forma: str,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki: str | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        status_vat="niezarejestrowany",
        forma_opodatkowania=forma,
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
    )


def _pary(terminy) -> list[tuple[date, str]]:
    return [(t.data, t.opis) for t in terminy]


# --- nazwy z przepisów ---------------------------------------------------------


@pytest.mark.parametrize(
    ("forma", "zeznanie", "zaliczka"),
    [
        ("liniowy", "PIT-36L", "Zaliczka PIT-36L"),
        ("skala", "PIT-36", "Zaliczka PIT (PIT-36)"),
        ("ryczalt", "PIT-28", "Ryczałt od przychodów ewidencjonowanych"),
    ],
)
def test_opis_formy_daje_wzor_zeznania_i_nazwe_zaliczki(forma, zeznanie, zaliczka):
    opis = terminarz_model.opis_formy(forma)
    assert (opis.zeznanie, opis.zaliczka) == (zeznanie, zaliczka)


def test_forma_spoza_listy_to_odmowa_a_nie_pit_36l():
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        terminarz_model.opis_formy("estonski")
    assert wyjatek.value.kod == "terminarz.forma_nieznana"


@pytest.mark.parametrize(
    ("forma", "tekst"),
    [
        ("liniowy", "Zeznanie PIT-36L za 2027 i wpłata podatku z zeznania"),
        ("skala", "Zeznanie PIT-36 za 2027 i wpłata podatku z zeznania"),
        ("ryczalt", "Zeznanie PIT-28 za 2027 i wpłata podatku z zeznania"),
    ],
)
def test_zeznanie_roczne_opisuje_zlozenie_i_wplate_bez_pauzy(forma, tekst):
    assert terminarz_model.zeznanie_roczne_opis(2027, forma) == tekst
    assert "—" not in tekst and "–" not in tekst


@pytest.mark.parametrize(
    ("okres", "tekst"),
    [("2026-06", "II kwartał 2026"), ("2027-03", "I kwartał 2027"), ("2026-12", "IV kwartał 2026")],
)
def test_opis_kwartalu_wskazuje_kwartal_konczacy_sie_w_okresie(okres, tekst):
    assert terminarz_model.opis_kwartalu(okres) == tekst


def test_rok_zeznania_przesuwa_sie_po_30_kwietnia_z_uwzglednieniem_swiat():
    assert terminarz_model.rok_zeznania_nastepnego(date(2027, 4, 1)) == 2026
    # 30.04.2027 minęło, a zeznanie za 2027 upływa 2.05.2028 (30.04.2028 niedziela, 1.05 święto).
    assert terminarz_model.rok_zeznania_nastepnego(date(2027, 5, 1)) == 2027
    assert terminarz_model.rok_zeznania_nastepnego(date(2028, 1, 10)) == 2027
    # 30.04.2028 to niedziela, 1.05 to święto, więc termin przesuwa się na 2.05.2028: w tym dniu zeznanie za 2027 jeszcze jest,
    # a 3.05.2028 już nie. Bez przesunięcia 2.05 byłby po terminie i funkcja dałaby 2028.
    assert terminarz_model.rok_zeznania_nastepnego(date(2028, 5, 2)) == 2027
    assert terminarz_model.rok_zeznania_nastepnego(date(2028, 5, 3)) == 2028


@pytest.mark.parametrize(
    ("miesiac", "termin"),
    [("2026-11", date(2026, 12, 20)), ("2026-12", date(2026, 12, 31)), ("2026-01", date(2026, 2, 20))],
)
def test_oswiadczenie_o_ryczalcie_wedlug_art_9_ust_1(miesiac, termin):
    assert podatki_ryczalt.termin_oswiadczenia_o_ryczalcie(miesiac) == termin


def test_roczne_kpir_bierze_wzor_z_formy_a_bez_formy_nie_podstawia_zeznania():
    przesuwane, _ = terminarz_model.roczne_kpir(
        date(2027, 5, 1), jpk_za_rok=None, forma_zeznania="skala"
    )
    assert przesuwane[0] == (
        date(2028, 4, 30),
        "Zeznanie PIT-36 za 2027 i wpłata podatku z zeznania",
    )

    przesuwane, _ = terminarz_model.roczne_kpir(date(2027, 5, 1), jpk_za_rok=None, forma_zeznania=None)
    assert not any("Zeznanie" in opis for _, opis in przesuwane)


# --- terminy skrzynki wg formy z profilu -----------------------------------------


def test_liniowy_rok_2027_ma_zeznanie_na_2_05_2028(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="liniowy")

    terminy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10)))

    assert (date(2028, 5, 2), "Zeznanie PIT-36L za 2027 i wpłata podatku z zeznania") in terminy
    assert (date(2028, 1, 20), "Zaliczka PIT-36L za poprzedni miesiąc") in terminy


def test_skala_rok_2027_ma_pit_36_a_nie_pit_36l(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="skala")

    opisy = [opis for _, opis in _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10)))]

    assert "Zeznanie PIT-36 za 2027 i wpłata podatku z zeznania" in opisy
    assert "Zaliczka PIT (PIT-36) za poprzedni miesiąc" in opisy
    assert not any("PIT-36L" in opis for opis in opisy)


def test_ryczalt_rok_2027_ma_pit_28_i_bez_zaliczki_pit(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="ryczalt")

    terminy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10)))

    assert (date(2028, 5, 2), "Zeznanie PIT-28 za 2027 i wpłata podatku z zeznania") in terminy
    assert (date(2028, 1, 20), "Ryczałt od przychodów ewidencjonowanych za 12.2027") in terminy
    assert not any("PIT-36" in opis or "Zaliczka PIT" in opis for _, opis in terminy)


def test_ryczalt_miesieczny_za_grudzien_wplata_20_stycznia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="ryczalt")

    terminy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 15)))

    assert (date(2027, 1, 20), "Ryczałt od przychodów ewidencjonowanych za 12.2026") in terminy
    assert not any("PIT-36L" in opis or "Zaliczka PIT" in opis for _, opis in terminy)


def test_ryczalt_kwartalny_od_2027_zdejmuje_miesieczne_i_daje_kwartalna(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), do=date(2026, 12, 31), forma="ryczalt")
    _profil(conn, od=date(2027, 1, 1), forma="ryczalt", wplaty_ryczaltu="kwartalna")

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 15))

    # Za grudzień 2026 płaci się wg profilu, który wtedy obowiązywał: miesięcznie.
    assert (date(2027, 1, 20), "Ryczałt od przychodów ewidencjonowanych za 12.2026") in _pary(terminy)
    # 20.02 i 20.03.2027 (soboty) nie mają pozycji: wpłaty za styczeń i luty nie są miesięczne.
    dat_ustawowych = {t.data_ustawowa for t in terminy}
    assert date(2027, 2, 20) not in dat_ustawowych
    assert date(2027, 3, 20) not in dat_ustawowych
    assert (date(2027, 4, 20), "Ryczałt od przychodów ewidencjonowanych za I kwartał 2027") in _pary(terminy)
    # Przy 15.01 pierwszeństwo ma grudzień 2026, więc asercje wyżej nie widzą wpłat za styczeń i luty: `_wplaty_pit_i_ryczaltu`
    # zwraca najbliższą wpłatę każdego rodzaju. Dzień po 20.01 grudzień minął i wpłata miesięczna za styczeń (termin 20.02, sobota,
    # przesunięty na 22.02) byłaby widoczna, gdyby kod ją dawał. Oczekiwana jest tylko kwartalna za I kwartał (20.04.2027, wtorek).
    po_terminie = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 1, 21))
    wplaty = [(t.data, t.opis) for t in po_terminie if t.opis.startswith("Ryczałt od przychodów")]
    assert wplaty == [(date(2027, 4, 20), "Ryczałt od przychodów ewidencjonowanych za I kwartał 2027")]
    # 20.02.2027 niesie tylko termin ZUS (DRA za styczeń), a nie miesięczny ryczałt: ten termin jest poprawny.
    assert [t.opis for t in po_terminie if t.data_ustawowa == date(2027, 2, 20)] == [
        "ZUS DRA i składka zdrowotna za poprzedni miesiąc"
    ]


def test_brak_profilu_na_1_stycznia_zeznania_daje_brak_a_nie_pit_36l(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), do=date(2026, 12, 31), forma="liniowy")

    dzisiaj = date(2028, 1, 10)
    opisy = [opis for _, opis in _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj))]
    assert not any(opis.startswith("Zeznanie") for opis in opisy)
    # Wpłata 20.01.2028 jest za grudzień 2027: bez profilu na ten miesiąc nie ma jej z nazwą, jest brak.
    assert not any(opis.startswith("Zaliczka") for opis in opisy)

    braki = uslugi_skrzynka._braki_toru_kpir(cfg, conn, dzisiaj)
    zeznanie = [b for b in braki if b.identyfikator == "termin:zeznanie-forma:2027"]
    assert len(zeznanie) == 1
    assert "PIT-36L, PIT-36 czy PIT-28" in zeznanie[0].zdanie
    wplata = [b for b in braki if b.identyfikator == "termin:wplata-forma:2027-12"]
    assert len(wplata) == 1
    assert "12.2027" in wplata[0].tytul
    uwaga = uslugi_skrzynka.uwaga_terminow(cfg, conn, dzisiaj)
    assert "Zeznanie roczne za 2027" in uwaga
    assert "Wpłata za 12.2027" in uwaga


# --- oświadczenie o wyborze ryczałtu (kontrola formy opodatkowania) --------------


def _wpis_ryczaltu(conn: sqlite3.Connection, data_uzyskania: str, kwota: str) -> None:
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, "
        "stawka_procent) VALUES (?, ?, ?, ?, '2', '17')",
        (data_uzyskania, data_uzyskania, f"FV/{data_uzyskania}", kwota),
    )


def test_pierwszy_przychod_ryczaltu_wyznacza_miesiac_oswiadczenia(conn):
    assert uslugi_ryczalt.miesiac_pierwszego_przychodu(conn, rok=2026) is None
    _wpis_ryczaltu(conn, "2026-11-03", "1000.00")
    _wpis_ryczaltu(conn, "2026-09-10", "500.00")
    assert uslugi_ryczalt.miesiac_pierwszego_przychodu(conn, rok=2026) == "2026-09"


def test_oswiadczenie_ryczaltu_jest_w_skrzynce_z_terminem_20_dnia_po_pierwszym_przychodzie(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="ryczalt")
    _wpis_ryczaltu(conn, "2026-09-10", "500.00")

    pozycje = uslugi_skrzynka._pozycje_formy_opodatkowania(cfg, conn, date(2026, 10, 1))

    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2026, 10, 20)
    assert "Art. 9 ust. 1 ustawy o ryczałcie" in pozycje[0].zdanie
    assert "PIT-36L" not in pozycje[0].zdanie


def test_ryczalt_od_1_stycznia_2027_ma_oswiadczenie_w_2027_z_terminem_po_sobocie(tmp_path, conn):
    """Ryczałt zaczyna się 1.01.2027 (rok 2026 liniowy), pierwszy przychód 15.01.2027: wybór w
    ciągu 20. dnia lutego, czyli 20.02.2027 (sobota), przesuwa się na poniedziałek 22.02.2027."""
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), do=date(2026, 12, 31), forma="liniowy")
    _profil(conn, od=date(2027, 1, 1), forma="ryczalt")
    _wpis_ryczaltu(conn, "2027-01-15", "1000.00")

    pozycje = uslugi_skrzynka._pozycje_formy_opodatkowania(cfg, conn, date(2027, 1, 20))

    assert len(pozycje) == 1
    assert pozycje[0].identyfikator == "kontrola:forma-opodatkowania:2027"
    assert pozycje[0].termin == date(2027, 2, 22)
    assert "Art. 9 ust. 1 ustawy o ryczałcie" in pozycje[0].zdanie


def test_oswiadczenie_ryczaltu_tylko_w_roku_jego_startu(tmp_path, conn):
    """Ryczałt od 1.01.2027 i dalej w 2028: w 2027 jest pozycja, w 2028 nie ma jej, mimo przychodu
    w styczniu 2028 (wybór z art. 9 ust. 1 obowiązuje w kolejnych latach, art. 9 ust. 1b)."""
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), do=date(2026, 12, 31), forma="liniowy")
    _profil(conn, od=date(2027, 1, 1), forma="ryczalt")
    _wpis_ryczaltu(conn, "2027-03-10", "1000.00")
    _wpis_ryczaltu(conn, "2028-01-12", "1000.00")

    pozycje_2027 = uslugi_skrzynka._pozycje_formy_opodatkowania(cfg, conn, date(2027, 3, 1))
    assert [p.termin for p in pozycje_2027] == [date(2027, 4, 20)]

    assert uslugi_skrzynka._pozycje_formy_opodatkowania(cfg, conn, date(2028, 1, 20)) == ()


def test_zmiana_z_ryczaltu_na_liniowy_ma_rezygnacje_w_terminie_art_9_ust_1b(tmp_path, conn):
    """Ryczałt w 2027, liniowy od 1.01.2028, pierwszy przychód w lutym 2028: rezygnacja z ryczałtu
    albo wybór liniowego do 20.03.2028 (poniedziałek). Termin jak przy art. 9a ust. 2 PIT."""
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), do=date(2026, 12, 31), forma="liniowy")
    _profil(conn, od=date(2027, 1, 1), do=date(2027, 12, 31), forma="ryczalt")
    _profil(conn, od=date(2028, 1, 1), forma="liniowy")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2028, data_spisu=date(2028, 1, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2028,
        miesiac="2028-02",
        data_zdarzenia=date(2028, 2, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("5000.00"),
        nip_pracodawcow=["9999999999"],
    )
    conn.commit()

    pozycje = uslugi_skrzynka._pozycje_formy_opodatkowania(cfg, conn, date(2028, 1, 10))

    assert len(pozycje) == 1
    assert pozycje[0].identyfikator == "kontrola:forma-opodatkowania:2028"
    assert pozycje[0].termin == date(2028, 3, 20)
    assert "rezygnacji z ryczałtu" in pozycje[0].tytul
    assert "Art. 9 ust. 1b ustawy o ryczałcie" in pozycje[0].zdanie


# --- zaległości zeznania rocznego wg formy --------------------------------------


def test_zaleglosc_zeznania_ryczaltu_zdejmuje_zlozenie_pit_28(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="ryczalt")

    def zeznania(wynik):
        return [(z.obowiazek, z.okres, z.termin) for z in wynik.pozycje if z.obowiazek.startswith("Zeznanie")]

    dzisiaj = date(2027, 5, 3)
    assert zeznania(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj)) == [
        ("Zeznanie PIT-28", "2026", date(2027, 4, 30))
    ]

    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-28",
        zlozono="2027-04-20 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    assert zeznania(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj)) == []


def test_liniowy_z_kwartalnymi_zaliczkami_ma_wplate_za_kwartal_a_nie_miesieczna(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil(conn, od=date(2026, 7, 14), forma="liniowy", zaliczki="kwartalne")
    # Rok 2027 jest po roku startu: bramka art. 22k ust. 11 liczy limit małego podatnika z kursem NBP, który
    # program musi mieć potwierdzony. Przychód 2026 r. to 0 zł, więc limit nie jest przekroczony.
    # Księga 2026 ma tylko spis z dnia startu: bez żadnych danych za 2026 r. bramka odmawia.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    podatki_maly.zapisz_kurs(
        conn,
        rok=2027,
        kurs=Decimal("4.2500"),
        tabela="250/A/NBP/2026",
        data_publikacji=date(2026, 10, 1),
    )

    opisy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 5, 1)))

    # Zaliczka za II kwartał 2027 (okres do 30.06) płatna 20.07.2027; za I kwartał upłynęła 20.04.
    assert (date(2027, 7, 20), "Zaliczka PIT-36L za II kwartał 2027") in opisy
    assert not any(opis == "Zaliczka PIT-36L za poprzedni miesiąc" for _, opis in opisy)


def _cfg_koniec_w_maju(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "data_zakonczenia": date(2026, 5, 31),
                "status_vat": "niezarejestrowany",
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_koniec_w_maju_zaliczka_za_niepelny_kwartal_ma_termin_20_lipca(tmp_path, conn):
    """Koniec działalności 31.05.2026, zaliczki kwartalne (art. 44 ust. 3g pkt 3 i ust. 6 ustawy o PIT).
    Zaliczka za niepełny II kwartał ma okres 2026-06 (miesiąc 3 kwartału, choć po końcu działalności) i jest płatna
    20. dnia miesiąca po kwartale: 20.07.2026 (poniedziałek). Kwota 950 zł (19 % z 5 000 zł) jest w widoku
    czerwca, termin jej nie niesie."""
    cfg = _cfg_koniec_w_maju(tmp_path)
    # Rok startu 2026: kwartalne wymagają odpowiedzi o wcześniejszej działalności (art. 22k ust. 11).
    _profil(conn, od=date(2026, 1, 1), forma="liniowy", zaliczki="kwartalne", wczesniejsza_dzialalnosc=False)

    opisy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 6, 15)))

    assert (date(2026, 7, 20), "Zaliczka PIT-36L za II kwartał 2026") in opisy
    assert not any(data == date(2026, 6, 20) and "PIT-36L" in opis for data, opis in opisy)


def test_koniec_w_maju_firma_na_zaliczkach_miesiecznych_ma_termin_20_czerwca(tmp_path, conn):
    """Firma na zaliczkach miesięcznych: koniec w maju nie zmienia terminu zaliczki za maj. Ustawowy termin
    20.06.2026 to sobota, więc przesuwa się na poniedziałek 22.06.2026 (art. 12 § 5 Ordynacji podatkowej)."""
    cfg = _cfg_koniec_w_maju(tmp_path)
    _profil(conn, od=date(2026, 1, 1), forma="liniowy")

    opisy = _pary(uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 6, 15)))

    assert (date(2026, 6, 22), "Zaliczka PIT-36L za poprzedni miesiąc") in opisy
    assert not any(data == date(2026, 7, 20) and "PIT-36L" in opis for data, opis in opisy)
