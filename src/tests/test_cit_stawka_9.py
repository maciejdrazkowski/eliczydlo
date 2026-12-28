"""Stawka CIT 9%: warunki art. 19 ust. 1 pkt 2 i 1a–1e oraz zaliczki z art. 25 ust. 1g.

Wartości oczekiwane są policzone ręcznie z przepisu, nie z kodu:

* limit roku z lit. a: 2 000 000 euro × kurs 4,2763 = 8 552 600 zł, w zaokrągleniu
  do 1000 zł (połowa w górę) = 8 553 000 zł;
* limit z lit. b (rok inny niż 12-miesięczny): 1/12 × 2 000 000 euro × pełne miesiące,
  np. 15.03–31.12.2027 to 9 pełnych miesięcy (kwiecień–grudzień): 1 500 000 euro × 4,3;
* pierwszy dzień roboczy 2027 to 4.01 (1.01 wolne, 2.01 sobota, 3.01 niedziela).

Sieci nie ma: kurs pochodzi z atrapy tabeli NBP (`potwierdz_stawke_cit_testowo`).

MUTACJA-DOWOD: zmiana `stawka_cit` tak, by zawsze zwracała 9% przy
potwierdzeniu, czerwieni `test_zaliczka_po_przekroczeniu_limitu_idzie_19_procent`;
usunięcie odmowy przy braku potwierdzenia czerwieni
`test_bez_potwierdzenia_program_odmawia_i_nie_zgaduje_stawki`.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.kursy import nbp
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaDekretu
from tests.conftest import kontekst_testowy, potwierdz_stawke_cit_testowo
from tests.test_podatki_cit import spolka  # noqa: F401  (fixtura spółki 2027)

_DZIEN_PIERWSZY_2027 = date(2027, 1, 4)


def test_pierwszy_dzien_roboczy_roku_2027_to_4_stycznia():
    assert podatki_cit.pierwszy_dzien_roboczy(date(2027, 1, 1)) == _DZIEN_PIERWSZY_2027


def test_limit_roku_12_miesiecy_z_kursu_zaokragla_do_1000_zl():
    # 2 000 000 euro × 4,2763 = 8 552 600 zł → w zaokrągleniu do 1000 zł: 8 553 000 zł
    assert nbp.przelicz_euro(Decimal("2000000"), Decimal("4.2763")) == Decimal("8553000")


def test_zaokraglenie_polowa_idzie_w_gore():
    # 1500 euro × 0,5 = 750 zł → 1000 zł (połowa w górę)
    assert nbp.przelicz_euro(Decimal("1500"), Decimal("0.5")) == Decimal("1000")


def test_zaokraglenie_dokladnej_polowy_tysiaca_idzie_w_gore():
    # 5000 euro × 0,5 = 2 500 zł = 2,5 tys. zł. Połowa w górę daje 3 tys. zł (3 000 zł).
    # ROUND_HALF_EVEN i ROUND_HALF_DOWN dają 2 tys. zł (2 000 zł), więc zmiana trybu czerwieni ten test.
    assert nbp.przelicz_euro(Decimal("5000"), Decimal("0.5")) == Decimal("3000")


def test_przeliczenie_odmawia_zerowego_kursu():
    with pytest.raises(NieprawidloweDaneError):
        nbp.przelicz_euro(Decimal("2000000"), Decimal("0"))


def test_kurs_dnia_nie_schodzi_wstecz(monkeypatch):
    """Dzień bez tabeli (tu: 404) to błąd, a nie kurs z poprzedniego dnia."""
    import httpx

    monkeypatch.setattr(nbp, "_dzis", lambda: date.max)

    zapytania: list[str] = []

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        zapytania.append(request.url.path)
        return httpx.Response(404, json={"code": 404})

    wynik = nbp.kurs_dnia(
        "EUR",
        date(2026, 12, 14),
        client=httpx.Client(transport=httpx.MockTransport(odpowiedz)),
    )
    assert wynik.kurs is None
    assert wynik.blad is not None and "2026-12-14" in wynik.blad
    assert zapytania == ["/api/exchangerates/tables/A/2026-12-14/"]


def test_limit_roku_15_03_do_31_12_liczy_pelne_miesiace(spolka):
    cfg, conn, okres_id, _ = spolka
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    okres_krotki = dataclasses.replace(okres, data_od=date(2027, 3, 15), data_do=date(2027, 12, 31))
    # 9 pełnych miesięcy (kwiecień–grudzień): 1 500 000 euro × 4,3 = 6 450 000 zł
    assert podatki_cit.limit_przychodow_zl(okres_krotki, kurs=Decimal("4.3")) == Decimal("6450000")


def test_limit_18_miesiecy_idzie_proporcjonalnie(spolka):
    cfg, conn, okres_id, _ = spolka
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    okres_18 = dataclasses.replace(okres, data_od=date(2027, 7, 1), data_do=date(2028, 12, 31))
    # 18 pełnych miesięcy: 3 000 000 euro × 4,3 = 12 900 000 zł
    assert podatki_cit.limit_przychodow_zl(okres_18, kurs=Decimal("4.3")) == Decimal("12900000")


def test_bez_potwierdzenia_program_odmawia_i_nie_zgaduje_stawki(spolka, monkeypatch):
    cfg, conn, okres_id, _ = spolka
    monkeypatch.setattr(podatki_cit, "potwierdzenie_stawki", lambda conn, okres: None)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_potwierdzenia_stawki"


def test_potwierdzony_maly_podatnik_ma_9_procent_w_zaliczce(spolka):
    cfg, conn, okres_id, _ = spolka
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.09")


def test_status_z_roku_poprzedniego_nie_daje_9_procent_w_zaliczce(spolka):
    """Scenariusz z uwagi C184#3: kartoteka od 2026-01-01 ze statusem małego podatnika, a okres 2027
    potwierdzony bez pytania o status. Zaliczka za marzec 2027 nie idzie 9%, bo status nie jest
    potwierdzony na 2027 (program nie zgaduje). Kod odmowy: podatki.cit_status_niepotwierdzony_na_rok."""
    cfg, conn, okres_id, _ = spolka
    conn.execute("UPDATE profil_cit SET obowiazuje_od = '2026-01-01'")
    conn.commit()
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_status_niepotwierdzony_na_rok"


def test_wylaczenie_z_ust_1a_daje_19_procent(spolka):
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, ust_1a=True)
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")


def test_wylaczenie_z_ust_1c_daje_19_procent(spolka):
    """Wyłączenie z art. 19 ust. 1c (podział albo wniesienie przedsiębiorstwa aportem) bez żadnego przychodu:
    przy limicie i zerowym przychodzie zaliczka byłaby 9%, więc 19% dowodzi, że ust_1c działa."""
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, ust_1c=True)
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")


def test_zyski_kapitalowe_odmawiaja_zaliczki_i_zeznania(spolka):
    """Art. 19 ust. 1 pkt 2: 9 % dotyczy dochodów innych niż z zysków kapitałowych, więc przy zyskach
    kapitałowych podatek dzieli się na dwa źródła. Program ich nie rozdziela i nie liczy 19 % na całość.
    Przykład: dochód operacyjny 500 000 zł i zysk kapitałowy 1 000 zł. Poprawnie 9 % × 500 000 zł + 19 % × 1 000 zł
    = 45 000 zł + 190 zł = 45 190 zł; 19 % na całość dawałoby 95 190 zł. Program odmawia, jak CIT-8.
    """
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, zyski_kapitalowe=True)
    with pytest.raises(PodatkiError) as blad_zaliczki:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad_zaliczki.value.kod == "podatki.cit_zyski_kapitalowe"
    with pytest.raises(PodatkiError) as blad_zeznania:
        uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert blad_zeznania.value.kod == "podatki.cit_zyski_kapitalowe"


def test_zyski_kapitalowe_ponad_limitem_daja_19_procent_bez_odmowy(spolka):
    """Art. 19 ust. 1 pkt 1 i 2: ponad limit 9% przestaje obowiązywać i cała podstawa idzie 19%, więc zysk
    kapitałowy nie wymaga rozdzielenia źródeł i program nie odmawia. Ręcznie: kurs 0,0045 daje limit
    2 000 000 × 0,0045 = 9 000 zł. Przychód marca to 10 000 zł (konto 700), a roku 10 300 zł: oba ponad limit,
    więc 19%. Przy kursie 0,0055 (limit 11 000 zł) przychód mieści się w limicie i zyski kapitałowe nadal
    odmawiają."""
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="0.0045", zyski_kapitalowe=True)
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03").stawka == Decimal("0.19")
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).stawka == Decimal("0.19")
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="0.0055", zyski_kapitalowe=True)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_zyski_kapitalowe"


def test_zaliczka_po_przekroczeniu_limitu_idzie_19_procent(spolka):
    """Przychód marca (10 000 zł, konto 700) przy limicie 9 000 zł (kurs 0,0045 daje
    2 000 000 × 0,0045 = 9 000 zł) przekracza limit: marzec już 19%, luty jeszcze 9%,
    bo do końca lutego przychód wynosi zero."""
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="0.0045")
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-02").stawka == Decimal("0.09")
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03").stawka == Decimal("0.19")


def test_ewidencja_roczna_stawka_zalezy_od_przychodu_roku(spolka):
    """Przychód roku 10 300 zł (700: 10 000 zł, 760: 300 zł). Limit 11 000 zł (kurs 0,0055)
    mieści go, limit 9 000 zł (kurs 0,0045) nie."""
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="0.0055")
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).stawka == Decimal("0.09")
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="0.0045")
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).stawka == Decimal("0.19")


def test_kurs_z_innego_dnia_niz_przepis_odmawia(spolka):
    cfg, conn, okres_id, _ = spolka
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    podatki_cit.zapisz_potwierdzenie_stawki(
        conn,
        okres=okres,
        ust_1a=False,
        ust_1c=False,
        zyski_kapitalowe=False,
        dzien_kursu=date(2027, 1, 5),
        kurs=Decimal("4.2763"),
        tabela="001/A/NBP/2027",
        data_publikacji=date(2027, 1, 5),
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_kurs_nie_z_dnia_przepisu"


def test_brak_kursu_w_nbp_nic_nie_zapisuje(spolka, monkeypatch):
    cfg, conn, okres_id, _ = spolka
    przed = uslugi_cit.potwierdzenie_stawki(conn, okres_id=okres_id)
    assert przed is not None
    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: nbp.WynikKursu(
            waluta=waluta, na_dzien=dzien, blad="awaria sieci w teście"
        ),
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.potwierdz_stawke(
            conn,
            kontekst=kontekst_testowy("potwierdzenie bez kursu"),
            okres_id=okres_id,
            ust_1a=True,
            ust_1c=True,
            zyski_kapitalowe=True,
        )
    assert blad.value.kod == "podatki.cit_brak_kursu_nbp"
    po = uslugi_cit.potwierdzenie_stawki(conn, okres_id=okres_id)
    assert po is not None
    assert (po.ust_1a, po.ust_1c, po.zyski_kapitalowe) == (False, False, False)
    assert po.kurs == Decimal("4.2763")


def test_zadanie_kolejki_stawki_wola_adapter_z_trzema_odpowiedziami():
    """Strona nie ma sieci: potwierdzenie idzie kolejką workera. Rodzaj ma adapter
    i parametry zgodne z tym, co adapter przyjmuje."""
    import inspect

    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import kolejka
    from eliczydlo.worker import rodzaje as rodzaje_workera

    assert rodzaje_workera.adapter("cit_stawka_potwierdz") is polecenia.potwierdz_stawke_cit
    przyjmowane = set(inspect.signature(polecenia.potwierdz_stawke_cit).parameters) - {
        "cfg",
        "conn",
        "kontekst",
        "client",
    }
    assert set(kolejka.PARAMETRY["cit_stawka_potwierdz"]) == przyjmowane


def test_forma_ryczalt_odmawia_zaliczki_i_nie_zgaduje_stawki(spolka):
    """Estoński CIT jest poza programem: kartoteka z formą „ryczalt” daje odmowę
    kodem, a nie 9% ani 19%. Stawka z potwierdzeniem nie ma tu znaczenia."""
    cfg, conn, okres_id, _ = spolka
    conn.execute("DELETE FROM profil_cit")
    conn.commit()
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT ryczałt"),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała ZW nr 4/2027 — wybór ryczałtu od dochodów spółek",
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_forma_ryczalt"


_KONIEC_CZERWCA = date(2027, 6, 30)


def _dopisz_przychod(conn, data: date, kwota: Decimal) -> None:
    """Sprzedaż na 700 (Ma) i należność na 200 (Wn): przychód zespołu 7 rośnie o `kwota`."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("przychód testowy"),
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Sprzedaż testowa",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=kwota),
        ],
    )


def test_granica_limitu_roku_9_i_19_procent(spolka):
    """Limit roku 2027 przy kursie 4,2763 to 8 553 000 zł (2 000 000 euro × 4,2763, w zaokrągleniu
    do 1000 zł). Przychód dokładnie 8 553 000 zł mieści się w limicie: 9%. Złotówka więcej: 19%."""
    cfg, conn, okres_id, _ = spolka
    przychod_przed = podatki_cit.przychod_narastajaco(
        conn,
        okres=ksiegi_model.okres_po_id(conn, okres_id),
        na_dzien=_KONIEC_CZERWCA,
    )
    _dopisz_przychod(conn, date(2027, 6, 1), Decimal("8553000") - przychod_przed)
    assert podatki_cit.przychod_narastajaco(
        conn,
        okres=ksiegi_model.okres_po_id(conn, okres_id),
        na_dzien=_KONIEC_CZERWCA,
    ) == Decimal("8553000")
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.09")

    _dopisz_przychod(conn, date(2027, 6, 2), Decimal("1.00"))
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.19")


def test_zaliczki_przekroczenie_limitu_w_czerwcu_od_czerwca_19_procent(spolka):
    """Limit 8 600 000 zł (kurs 4,3000). Przychód narastająco 8 000 000 zł do maja: maj 9%.
    Po 1 000 000 zł sprzedaży w czerwcu przychód to 9 000 000 zł: czerwiec już 19%."""
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="4.3000")
    _dopisz_przychod(conn, date(2027, 5, 15), Decimal("8000000") - Decimal("10300"))
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-05").stawka == Decimal("0.09")

    _dopisz_przychod(conn, date(2027, 6, 10), Decimal("1000000"))
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.19")


def _karta_profilu(status: str, obowiazuje_od: date) -> podatki_cit.ProfilCit:
    return podatki_cit.ProfilCit(
        id=1,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=None,
        status_podatnika=status,
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test",
    )


def _okres_obrotowy(nazwa: str, od: date, do: date) -> ksiegi_model.OkresObrotowy:
    return ksiegi_model.OkresObrotowy(id=1, nazwa=nazwa, data_od=od, data_do=do, status="otwarty")


@pytest.mark.parametrize(
    ("okres", "obowiazuje_od", "potwierdzony"),
    [
        # Rok kalendarzowy jako okres: status z tego roku potwierdza, z poprzedniego nie.
        (_okres_obrotowy("2027", date(2027, 1, 1), date(2027, 12, 31)), date(2027, 1, 1), True),
        (_okres_obrotowy("2027", date(2027, 1, 1), date(2027, 12, 31)), date(2026, 1, 1), False),
        # Pierwszy okres 1.09.2026–31.12.2027: kartoteka z jego początku potwierdza także 2027.
        (_okres_obrotowy("2026/2027", date(2026, 9, 1), date(2027, 12, 31)), date(2026, 9, 1), True),
        # Okres 1.07.2026–30.06.2027: kartoteka z 1.07.2026 potwierdza, kartoteka sprzed okresu już nie.
        (_okres_obrotowy("2026/2027", date(2026, 7, 1), date(2027, 6, 30)), date(2026, 7, 1), True),
        (_okres_obrotowy("2026/2027", date(2026, 7, 1), date(2027, 6, 30)), date(2026, 1, 1), False),
        # Dzień bez okresu obrotowego nie ma roku podatkowego.
        (None, date(2027, 1, 1), False),
    ],
)
def test_status_malego_potwierdzony_na_rok_podatkowy_a_nie_kalendarzowy(okres, obowiazuje_od, potwierdzony):
    assert _karta_profilu("maly", obowiazuje_od).status_potwierdzony_w(okres) is potwierdzony


def test_status_pozostaly_nie_zalezy_od_okresu():
    assert _karta_profilu("pozostaly", date(2026, 1, 1)).status_potwierdzony_w(None) is True


def test_rozpoczynajacy_9_procent_bez_wylaczen_a_z_ust_1a_19_procent(spolka):
    """Podatnik rozpoczynający (art. 19 ust. 1e) w limicie: 9%. Z wyłączeniem z ust. 1a: 19%."""
    cfg, conn, okres_id, _ = spolka
    conn.execute("DELETE FROM profil_cit")
    conn.commit()
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT rozpoczęcie"),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="rozpoczynajacy",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="rozpoczęcie działalności w 2027 — art. 19 ust. 1e ustawy o CIT",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03").stawka == Decimal("0.09")

    potwierdz_stawke_cit_testowo(conn, okres_id, ust_1a=True)
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03").stawka == Decimal("0.19")


def test_zaliczka_limit_nie_skaluje_sie_do_dlugosci_okresu(spolka):
    """Okres 1.01–30.06.2027 (6 miesięcy), kurs 4,3000.

    Rozliczenie roczne (art. 19 ust. 1 pkt 2 lit. b): 1/12 × 2 000 000 euro × 6 = 1 000 000 euro × 4,3
    = 4 300 000 zł. Zaliczka za marzec (art. 25 ust. 1g): 2 000 000 euro × 4,3 = 8 600 000 zł, bez skalowania.
    Przychód do 31.03.2027: 5 000 000 zł sprzedaży i kilka tysięcy zł z fixture. To ponad 4 300 000 zł,
    ale poniżej 8 600 000 zł: zaliczka za marzec 9%, rozliczenie roczne 19%.
    """
    cfg, conn, okres_id, _ = spolka
    potwierdz_stawke_cit_testowo(conn, okres_id, kurs="4.3000")
    _dopisz_przychod(conn, date(2027, 3, 15), Decimal("5000000"))
    okres = dataclasses.replace(ksiegi_model.okres_po_id(conn, okres_id), data_do=date(2027, 6, 30))

    zaliczka = podatki_cit.zaliczka(
        conn, okres=okres, miesiac="2027-03", poczatek_dzialalnosci=date(2027, 1, 1)
    )
    assert zaliczka.stawka == Decimal("0.09")

    karta = podatki_cit.profil(conn, date(2027, 6, 30))
    stawka_roczna = podatki_cit.stawka_cit(
        conn,
        okres=okres,
        karta=karta,
        na_dzien=date(2027, 6, 30),
        poczatek_dzialalnosci=date(2027, 1, 1),
        zaliczka=False,
    )
    assert stawka_roczna == Decimal("0.19")


def test_rozpoczynajacy_odmawia_w_roku_po_rozpoczeciu(spolka):
    """Art. 19 ust. 1e: warunek małego podatnika nie dotyczy rozpoczynających tylko w roku rozpoczęcia.
    Kartoteka „rozpoczynający” od 1.01.2027 nie daje 9% w 2028, bo program nie wie, czy sprzedaż 2027 mieściła się
    w limicie. Dotąd 9% obowiązywało przez cały czas, dopóki kartoteka była otwarta.
    """
    cfg, conn, okres_id, _ = spolka
    conn.execute("DELETE FROM profil_cit")
    conn.commit()
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT rozpoczęcie"),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="rozpoczynajacy",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="rozpoczęcie działalności w 2027 — art. 19 ust. 1e ustawy o CIT",
    )
    okres_2028 = dataclasses.replace(
        ksiegi_model.okres_po_id(conn, okres_id),
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    karta = podatki_cit.profil(conn, date(2028, 3, 31))
    with pytest.raises(PodatkiError) as blad:
        podatki_cit.stawka_cit(
            conn,
            okres=okres_2028,
            karta=karta,
            na_dzien=date(2028, 3, 31),
            poczatek_dzialalnosci=date(2027, 1, 1),
            zaliczka=True,
        )
    assert blad.value.kod == "podatki.cit_rozpoczynajacy_poza_rokiem"


def test_przychod_spoza_ksiag_wchodzi_do_progu_9_procent(spolka):
    """Księgi: 8 000 000 zł przychodu do 1.06.2027 mieszczą się w limicie 8 553 000 zł (2 000 000 euro × 4,2763,
    w zaokrągleniu do 1000 zł): 9%. Ewidencja dokłada 1 000 000 zł przychodu podatkowego spoza ksiąg (np.
    świadczenie nieodpłatne): przychód podatkowy 9 000 000 zł ponad limit, 19%.
    """
    cfg, conn, okres_id, _ = spolka
    przed = podatki_cit.przychod_narastajaco(
        conn, okres=ksiegi_model.okres_po_id(conn, okres_id), na_dzien=_KONIEC_CZERWCA
    )
    _dopisz_przychod(conn, date(2027, 6, 1), Decimal("8000000") - przed)
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.09")

    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("przychód spoza ksiąg"),
        okres_id=okres_id,
        data_ujecia=date(2027, 6, 1),
        rodzaj="przychod_podatkowy_spoza_ksiag",
        kwota=Decimal("1000000"),
        opis="Świadczenie nieodpłatne",
        podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
    )
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.19")


def test_przychod_niepodatkowy_schodzi_z_progu_9_procent(spolka):
    """Księgi: 9 000 000 zł przychodu, z tego 1 000 000 zł ujęte w księgach, ale niebędące przychodem podatkowym.
    Przychód podatkowy 8 000 000 zł mieści się w limicie 8 553 000 zł: 9%. Bez odjęcia 9 000 000 zł: 19%.
    """
    cfg, conn, okres_id, _ = spolka
    przed = podatki_cit.przychod_narastajaco(
        conn, okres=ksiegi_model.okres_po_id(conn, okres_id), na_dzien=_KONIEC_CZERWCA
    )
    _dopisz_przychod(conn, date(2027, 6, 1), Decimal("9000000") - przed)
    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("przychód niepodatkowy"),
        okres_id=okres_id,
        data_ujecia=date(2027, 6, 1),
        rodzaj="przychod_niepodatkowy",
        charakter="trwaly",
        kwota=Decimal("1000000"),
        opis="Umorzona pożyczka od wspólnika",
        podstawa_prawna="art. 12 ust. 4 ustawy o CIT",
    )
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06").stawka == Decimal("0.09")


def test_zwolnienie_z_zaliczek_czyta_odpowiedz_pod_rokiem_konca_okresu(spolka):
    """Okres 1.07.2026–30.06.2027 (rok niekalendarzowy). CIT-8 zapisuje odpowiedź „korzysta” pod rokiem końca
    okresu, czyli 2027, więc tylko ona zwalnia ten okres z zaliczek. Odpowiedź pod 2026 (rok początku) nie zwalnia.
    Ręcznie: przy odpowiedzi „tak” pod 2027 flaga zwolnienia jest prawdziwa; bez niej, albo z odpowiedzią tylko
    pod 2026, jest fałszywa. Przed poprawką program czytał rok początku, więc flaga była odwrotna."""
    cfg, conn, okres_id, _ = spolka
    okres = dataclasses.replace(
        ksiegi_model.okres_po_id(conn, okres_id),
        data_od=date(2026, 7, 1),
        data_do=date(2027, 6, 30),
    )
    # Okres po podmianie zaczyna się 1.07.2026, więc potwierdzenie musi mieć kurs z tego dnia; kurs z 4.01.2027
    # z fixtury dotyczy innego dnia i program by go odrzucił.
    podatki_cit.zapisz_potwierdzenie_stawki(
        conn,
        okres=okres,
        ust_1a=False,
        ust_1c=False,
        zyski_kapitalowe=False,
        dzien_kursu=date(2026, 7, 1),
        kurs=Decimal("4.2763"),
        tabela="001/A/NBP/2026",
        data_publikacji=date(2026, 7, 1),
    )
    conn.execute("INSERT INTO cit8_odpowiedz (rok, pole, wartosc) VALUES (2027, 'P_26_korzysta', '1')")
    zaliczka = podatki_cit.zaliczka(
        conn,
        okres=okres,
        miesiac="2027-03",
        poczatek_dzialalnosci=date(2026, 7, 1),
    )
    assert zaliczka.zwolniona_z_zaliczek is True

    conn.execute("DELETE FROM cit8_odpowiedz")
    conn.execute("INSERT INTO cit8_odpowiedz (rok, pole, wartosc) VALUES (2026, 'P_26_korzysta', '1')")
    zaliczka = podatki_cit.zaliczka(
        conn,
        okres=okres,
        miesiac="2027-03",
        poczatek_dzialalnosci=date(2026, 7, 1),
    )
    assert zaliczka.zwolniona_z_zaliczek is False


def test_zaliczka_kwartalna_odejmuje_podatek_do_konca_poprzedniego_kwartalu(spolka, monkeypatch):
    """Spółka na zaliczkach kwartalnych (art. 25 ust. 1c). Dochód narastająco na koniec miesiąca: styczeń 10 000 zł,
    luty 20 000 zł, marzec 30 000 zł, kwiecień 40 000 zł, maj 50 000 zł, czerwiec 60 000 zł. Podatek 9 % narastająco
    z każdego końca miesiąca: 900, 1800, 2700, 3600, 4500 i 5400 zł (ręcznie: 9 % z tych kwot).
    Zaliczka za marzec to 2700 zł − 0 zł, bo to pierwszy kwartał. Zaliczka za czerwiec to 5400 zł − 2700 zł
    (koniec marca, poprzedniego kwartału), a nie 5400 zł − 4500 zł (koniec maja, poprzedniego miesiąca).
    Dochód podstawiany przez `dochod_podatkowy`, bo test sprawdza odejmowanie, a nie rachunek dochodu."""
    cfg, conn, okres_id, _ = spolka
    conn.execute("UPDATE profil_cit SET czestotliwosc_zaliczek = 'kwartalna' WHERE obowiazuje_do IS NULL")
    conn.commit()
    dochod_narastajaco = {
        date(2027, 1, 31): Decimal("10000"),
        date(2027, 2, 28): Decimal("20000"),
        date(2027, 3, 31): Decimal("30000"),
        date(2027, 4, 30): Decimal("40000"),
        date(2027, 5, 31): Decimal("50000"),
        date(2027, 6, 30): Decimal("60000"),
    }

    class _Dochod:
        def __init__(self, dochod: Decimal) -> None:
            self.dochod = dochod

        def sprawdz(self) -> None:
            return None

    def _dochod_do_dnia(conn, *, okres, na_dzien: date) -> _Dochod:
        znane = [d for d in dochod_narastajaco if d <= na_dzien]
        return _Dochod(dochod_narastajaco[max(znane)] if znane else Decimal("0"))

    monkeypatch.setattr(podatki_cit, "dochod_podatkowy", _dochod_do_dnia)
    marzec = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    # Pierwszy kwartał: podatek poprzedniej zaliczki to zero (brak wcześniejszej zaliczki okresu).
    assert marzec.naleznosc_za_miesiac(Decimal("0")) == Decimal("2700")
    czerwiec = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06")
    # Podatek do końca marca: 9 % z 30 000 zł = 2700 zł, więc za czerwiec 5400 − 2700 = 2700 zł.
    assert czerwiec.naleznosc_za_miesiac(Decimal("2700")) == Decimal("2700")


def test_pozostaly_nie_dostaje_zaliczek_kwartalnych(spolka):
    """Art. 25 ust. 1b: zaliczki kwartalne tylko dla rozpoczynających w pierwszym roku i małych podatników.
    Kartoteka „pozostały” z kwartałami jest odmawiana i nie zapisuje wiersza."""
    cfg, conn, okres_id, _ = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit.ustal_profil(
            conn,
            obowiazuje_od=date(2028, 1, 1),
            status_podatnika="pozostaly",
            czestotliwosc_zaliczek="kwartalna",
            podstawa="uchwała wspólników 2028-01-02",
        )
    assert blad.value.kod == "podatki.cit_kwartalna_pozostaly"
    liczba = conn.execute("SELECT count(*) FROM profil_cit WHERE status_podatnika = 'pozostaly'").fetchone()[0]
    assert liczba == 0
