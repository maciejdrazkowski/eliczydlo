"""JPK_KR_PD(1): generator XML i podgląd na syntetycznym dokumencie.

Dane składa test z dataclass, bez bazy, więc sprawdza sam `buduj_xml`,
walidację XSD i podgląd sum. Ścieżki z bazą (`zbierz`, odmowy przed
zapisem) mają własne testy webowe i architektury. Ten plik pilnuje, że
dokument, który program wypuszcza, przechodzi schemat MF, a podgląd
czyta z niego te same liczby, które go zbudowały.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from lxml import etree

from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import obroty_salda, osoba
from eliczydlo.bledy import BazaError, KonfiguracjaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import pliki as core_pliki
from eliczydlo.core import plik_wyniku as core_plik_wyniku
from eliczydlo.core.plik_wyniku import PlikWynikuError
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import kr_pd
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi import ksiegi
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy, uzupelnij_braki_konfiguracji

SCHEMAT = SCHEMATY_XSD_DOMYSLNE / kr_pd.NAZWA_SCHEMATU
WALIDATOR = WalidatorXSD(SCHEMAT)
# Czas ze strefą Warszawy (zima, UTC+1). Plik ma nieść 09:00 UTC, nie 10:00.
DATA_WYTWORZENIA = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone(timedelta(hours=1)))


def _dane(*, obroty_wn_konta_400: int = 12300) -> kr_pd.DaneKrPd:
    """Jeden dekret: zakup 123,00 zł, Wn 400 / Ma 210. Wartości ZOiS
    zgadzają się z dziennikiem, chyba że test podaje inny obrót."""
    # Znacznik musi być z listy TMapKontaPOZ w tym samym XSD, którym
    # waliduje program, a nie z kopii w kodzie testu.
    znacznik = sorted(kr_pd._enum_znacznikow(SCHEMAT))[0]
    dekret = kr_pd.DekretKr(
        numer=1,
        nr_w_dzienniku=1,
        kontrahent=None,
        d_4="FV 1/01/2026",
        d_5="Zakup usług",
        d_6=date(2026, 1, 15),
        d_7=date(2026, 1, 15),
        d_8=date(2026, 1, 15),
        d_9="Jan Testowy",
        d_10="Zakup usług",
        d_11_grosze=12300,
        d_12_ksef=None,
        zapisy=(
            kr_pd.ZapisKr(lp=1, opis="Zakup usług", konto="400", strona="Wn", kwota_grosze=12300),
            kr_pd.ZapisKr(lp=2, opis="Zakup usług", konto="210", strona="Ma", kwota_grosze=12300),
        ),
    )
    zois = (
        kr_pd.WierszZoisKr(
            konto="400",
            nazwa="Koszty",
            nadrzedne="4",
            znacznik=znacznik,
            bo_wn_grosze=0,
            bo_ma_grosze=0,
            obroty_wn_grosze=obroty_wn_konta_400,
            obroty_ma_grosze=0,
            saldo_wn_grosze=obroty_wn_konta_400,
            saldo_ma_grosze=0,
        ),
        kr_pd.WierszZoisKr(
            konto="210",
            nazwa="Rozrachunki",
            nadrzedne="2",
            znacznik=znacznik,
            bo_wn_grosze=0,
            bo_ma_grosze=0,
            obroty_wn_grosze=0,
            obroty_ma_grosze=12300,
            saldo_wn_grosze=0,
            saldo_ma_grosze=12300,
        ),
    )
    podmiot = kr_pd.Podmiot(
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        regon=None,
        siedziba=kr_pd.Siedziba(
            wojewodztwo="pomorskie",
            powiat="gdański",
            gmina="Gdańsk",
            miejscowosc="Gdańsk",
            kod_pocztowy="80-000",
            nr_domu="1",
            ulica=None,
            nr_lokalu=None,
        ),
    )
    return kr_pd.DaneKrPd(
        okres_id=1,
        okres_od=date(2026, 1, 1),
        okres_do=date(2026, 12, 31),
        podmiot=podmiot,
        kontrahenci=(),
        zois=zois,
        dzienniki=(dekret,),
        rpd_grosze={pole: 0 for pole in kr_pd.POLA_RPD},
        zera=tuple(kr_pd.POLA_RPD),
        ostrzezenia=(),
    )


def _xml(dane: kr_pd.DaneKrPd) -> bytes:
    return kr_pd.buduj_xml(dane, kod_urzedu="2213", data_wytworzenia=DATA_WYTWORZENIA)


def test_cel_zlozenia_bez_flagi_to_zlozenie_pierwsze_a_korekta_daje_2():
    """CelZlozenia w nagłówku: bez wyboru korekty plik ma 1 (złożenie po raz pierwszy), a z
    `korekta=True` ma 2. Sumy pliku nie zależą od celu; sprawdzam sam znacznik w XML."""
    def cel(bajty: bytes) -> list[str]:
        return etree.fromstring(bajty).xpath("//*[local-name()='CelZlozenia']/text()")

    assert cel(_xml(_dane())) == ["1"]
    korekta = kr_pd.buduj_xml(
        _dane(), kod_urzedu="2213", data_wytworzenia=DATA_WYTWORZENIA, korekta=True
    )
    assert cel(korekta) == ["2"]


def test_data_wytworzenia_idzie_jako_utc_a_naiwny_czas_odmawia():
    # Czas lokalny z literą Z przesunąłby plik o godzinę (zima) albo dwie (lato).
    # Ze strefą Warszawy 10:00 to 09:00 UTC; naiwny czas nie może cicho dać `Z`.
    xml = _xml(_dane())
    naglowek = etree.fromstring(xml).find(f"{{{kr_pd.TNS}}}Naglowek")
    wytworzenie = naglowek.findtext(f"{{{kr_pd.TNS}}}DataWytworzeniaJPK")
    assert wytworzenie == "2026-02-01T09:00:00Z", wytworzenie
    with pytest.raises(ValueError):
        kr_pd.buduj_xml(_dane(), kod_urzedu="2213", data_wytworzenia=datetime(2026, 2, 1, 10, 0, 0))


def test_dokument_z_generatora_przechodzi_xsd_mf():
    wynik = WALIDATOR.waliduj(_xml(_dane()))
    assert wynik.ok, wynik.bledy


def test_podglad_czyta_te_same_liczby_co_dane():
    podglad = kr_pd.podglad(_xml(_dane()))
    assert podglad.liczba_dekretow == 1
    assert podglad.liczba_zapisow == 2
    assert podglad.suma_d_11 == Decimal("123.00")
    assert podglad.suma_z_4 == Decimal("123.00")
    assert podglad.suma_z_7 == Decimal("123.00")
    assert podglad.kod_urzedu == "2213"
    assert podglad.niezgodnosci == ()


def test_kazdy_rodzaj_roznicy_ma_pole_rpd():
    # Każdy rodzaj z katalogu CIT, poza amortyzacją (ta idzie po kierunku),
    # musi mieć pole RPD, a korekta z ewidencji musi dać pole, a nie wyjątek.
    # Pary wpisane na sztywno z pozycji RPD (K_2, K_4, K_7, K_8), a nie ze słownika
    # z modułu: porównanie ze słownikiem nie wykryje zamiany pól między sobą.
    katalog = set(podatki_cit.RODZAJE_ROZNIC) - {podatki_cit.RODZAJ_AMORTYZACJA}
    oczekiwane = {
        "nkup": "K_4",
        "przychod_niepodatkowy": "K_2",
        "koszt_podatkowy_spoza_ksiag": "K_8",
        "przychod_podatkowy_spoza_ksiag": "K_7",
    }
    assert katalog == set(oczekiwane)
    assert set(kr_pd.POLE_RODZAJU_ROZNICY) == katalog
    for rodzaj, pole in oczekiwane.items():
        assert kr_pd._pole_korekty(rodzaj, "zwieksza") == pole
        assert kr_pd._pole_korekty(rodzaj, "zmniejsza") == pole


def test_amortyzacja_idzie_po_kierunku_do_k5_albo_k8():
    assert kr_pd._pole_korekty(podatki_cit.RODZAJ_AMORTYZACJA, "zwieksza") == "K_5"
    assert kr_pd._pole_korekty(podatki_cit.RODZAJ_AMORTYZACJA, "zmniejsza") == "K_8"


def test_d_1_nie_idzie_kolejno_od_1_trafia_do_niezgodnosci_podgladu():
    # Plik z D_1 = 1,1 (zamiast 1,2) ma dawać niezgodność. Poprawny plik ma nie dawać.
    xml = _xml(_dane())
    assert kr_pd.podglad(xml).niezgodnosci == ()
    drzewo = etree.fromstring(xml)
    dzienniki = drzewo.findall(f"{{{kr_pd.TNS}}}Dziennik")
    assert len(dzienniki) == 1, "test zakłada jeden dekret; _dane daje jeden"
    # Dopisujemy drugi dziennik o D_1 = 1, żeby zepsuć numerację właśnie tak.
    drugi = etree.fromstring(etree.tostring(dzienniki[0]))
    drzewo.append(drugi)
    zepsuty = etree.tostring(drzewo)
    podglad = kr_pd.podglad(zepsuty)
    assert any("D_1 nie idzie kolejno od 1" in n for n in podglad.niezgodnosci), podglad.niezgodnosci


def test_rozjazd_dziennika_i_zois_trafia_do_niezgodnosci_podgladu():
    # Obrót Wn konta 400 w ZOiS inny niż suma Wn w dzienniku: podgląd
    # musi to pokazać, zamiast przepuścić plik jako zgodny.
    podglad = kr_pd.podglad(_xml(_dane(obroty_wn_konta_400=99999)))
    assert podglad.niezgodnosci, "rozjazd dziennika z ZOiS nie trafił do niezgodności"


# ---------------------------------------------------------------------
# Ścieżka z bazą: prawdziwa spółka, prawdziwe dekrety, prawdziwy XSD.
# Każdy test zaczyna od `zaloz_podmiot`, tak jak spółka u właściciela,
# a nie od ręcznie złożonej konfiguracji.
# ---------------------------------------------------------------------

_ROK = 2026
_KONTEKST_TESTU = "test JPK_KR_PD"
# Pierwszy okres spółki z 1.07.2026 trwa 18 miesięcy: bez podstawy program odmawia (art. 3 ust. 1 pkt 9 UoR).
_PODSTAWA_PIERWSZEGO_OKRESU = "pierwszy okres spółki od 1.07.2026"


def _zaloz_spolke_jpk(
    katalog: Path,
    *,
    data_rozpoczecia: date,
    okres_od: date,
    okres_do: date,
    nazwa: str,
    podstawa: str | None = None,
):
    """Spółka sp_zoo z jednym okresem obrotowym: plan kont, polityka, znaczniki kont.
    Dekrety dokłada test. Okres dłuższy niż 12 miesięcy wymaga `podstawa` (art. 3 ust. 1 pkt 9 UoR, decyzja człowieka).
    Zwraca (cfg, conn, okres_id)."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna="sp_zoo",
    )
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=okres_od)
    okres_id = ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=nazwa,
        data_od=okres_od, data_do=okres_do, podstawa=podstawa,
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=okres_od)
    ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=okres_od,
        uchwala_data=date(okres_od.year - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    # Znaczniki JPK_KR_PD: seed ich nie ma, a każde konto w ZOiS musi je mieć.
    # Kody to WARTOŚCI TESTÓW z TMapKontaPOZ (sprawdzane przez program przy
    # generowaniu). Nie są domyślnym mapowaniem programu: konto 860 po
    # zamknięciu okresu wchodzi do ZOiS, a mapowanie wyniku finansowego do
    # słownika wymaga decyzji księgowej (brak kodu dla 860 w materiałach MF).
    for numer, znacznik in (
        ("100", "BABIII1c1_SPKR"),
        ("210", "BPBIII3d_D12"),
        ("400", "RPBVII"),
        ("700", "RPAI_RKAI_POZ"),
        ("860", "BPAVI"),
        # 800 (kapitał, bilans otwarcia) ma obroty BO, więc musi mieć znacznik. BPBI1 to kapitał
        # podstawowy w pasywach. Wartość testowa, nie domyślne mapowanie programu.
        ("800", "BPBI1"),
    ):
        ksiegi.ustaw_znacznik_jpk_kr(conn, kontekst=kontekst, numer=numer, znacznik=znacznik)
    return cfg, conn, okres_id


@pytest.fixture
def spolka_jpk(tmp_path: Path):
    """Spółka z pierwszym okresem 2026 (1.01 do 31.12). Zwraca (cfg, conn, okres_id)."""
    cfg, conn, okres_id = _zaloz_spolke_jpk(
        tmp_path / "spolka",
        data_rozpoczecia=date(_ROK, 1, 1),
        okres_od=date(_ROK, 1, 1),
        okres_do=date(_ROK, 12, 31),
        nazwa=str(_ROK),
    )
    yield cfg, conn, okres_id
    conn.close()


def _dodaj_dekrety_testowe(conn, kontekst) -> None:
    """Zakup 123,00 zł (Wn 400 / Ma 100) i sprzedaż 1000,00 zł (Wn 100 / Ma 700).
    Obie strony zbilansowane, obie w okresie, rodzaj zwykły."""
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="Zakup usług",
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
        ],
    )
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 4, 5),
        data_zaksiegowania=date(_ROK, 4, 5),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )


def _potwierdz_wszystkie_zera(cfg, conn, okres_id, *, niezerowe: tuple[str, ...] = ()) -> None:
    """Potwierdza zera i zakres, tak jak robi to właściciel przed generowaniem. Pola z kwotą (`niezerowe`) pomija,
    bo program przyjmuje potwierdzenie wyłącznie dla zera.
    Zakresy są tu jawnie, bo spółka testowa nie jest CIT estońskim ani Załącznikiem 3."""
    zera = [pole for pole in kr_pd.POLA_RPD if pole not in niezerowe]
    uslugi_jpk_kr_pd.potwierdz_zera(
        cfg, conn, okres_id, zera, kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    uslugi_jpk_kr_pd.potwierdz_zakres(
        cfg, conn, okres_id, list(uslugi_jpk_kr_pd.ZAKRESY_NIEWYKRYWALNE),
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
    )


def _dziennik_z_pliku(xml: bytes) -> list[dict[str, str | None]]:
    """Dekrety `Dziennik` z pliku jako {pole: tekst} w kolejności pliku, bez zapisów `KontoZapis`."""
    wynik = []
    for el in etree.fromstring(xml).iter():
        if etree.QName(el).localname == "Dziennik":
            wynik.append({etree.QName(c).localname: c.text for c in el if etree.QName(c).localname != "KontoZapis"})
    return wynik


def test_sprzedaz_z_grudnia_zaksiegowana_w_styczniu_nie_blokuje_pliku(spolka_jpk):
    # Liczby policzone RECZNIE: sprzedaz 1000,00 (Wn 100 / Ma 700), data operacji 31.12.2026,
    # data zaksiegowania 05.01.2027, wiec numer dekretu jest NIZSZY niz przeksiegowanie wyniku.
    # Zamkniecie okresu daje przeksiegowanie 1000,00 (Wn 700 / Ma 860) z data zaksiegowania
    # 31.12.2026 i wyzszym numerem. Plik ma isc po dacie zaksiegowania: najpierw przeksiegowanie,
    # potem sprzedaz; kazdy dekret ma D_11 = 1000.00. Przed poprawka generator odmawia "chronologia".
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 12, 31),
        data_zaksiegowania=date(_ROK + 1, 1, 5),
        opis="Sprzedaż grudniowa",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    dzienniki = _dziennik_z_pliku(wynik.sciezka_xml.read_bytes())
    assert [d["D_1"] for d in dzienniki] == ["1", "2"]
    assert [d["D_8"] for d in dzienniki] == ["2026-12-31", "2027-01-05"]
    assert "Przeksięgowanie" in dzienniki[0]["D_10"]
    assert "Sprzedaż grudniowa" in dzienniki[1]["D_10"]
    assert [d["D_11"] for d in dzienniki] == ["1000.00", "1000.00"]


def test_konto_z_samym_dekretem_i_stornem_trafia_do_zois_i_dziennika(spolka_jpk):
    # Ręcznie: 123,00 zł na konto 400 (Wn) i storno czerwone tego dekretu. Obroty 400 to 123,00 + (-123,00) = 0,00,
    # więc samo zestawienie go nie pokazuje. Dziennik ma zapisy na 400 i 100, a każdy Z_3 musi być w S_1 ZOiS.
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    dekret_id = ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="Zakup pomyłkowy",
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
        ],
    )
    ksiegi.stornuj_dekret(
        conn, kontekst=kontekst, dekret_id=dekret_id, data_zaksiegowania=date(_ROK, 3, 11),
        opis="Storno pomyłkowego zakupu",
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    konta_zapisow = {el.text for el in etree.fromstring(wynik.xml_bytes).iter() if etree.QName(el).localname == "Z_3"}
    assert "400" in konta_zapisow
    assert konta_zapisow <= set(_wiersze_zois(wynik.xml_bytes))


def test_numer_dowodu_z_dekretu_bez_dokumentu_idzie_do_pliku(spolka_jpk):
    # Zakup 123,00 z dowodem FZ/77 z 8.03.2026 (typ zewnętrzny obcy, data operacji 10.03.2026) i sprzedaż 1000,00
    # bez dokumentu. Ręcznie: D_4 zakupu = FZ/77, D_5 = "Dowód zewnętrzny obcy", D_7 = 2026-03-08.
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="Zakup usług",
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
        ],
        typ_dowodu="zewnetrzny_obcy",
        numer_dowodu="FZ/77",
        data_dowodu=date(_ROK, 3, 8),
    )
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 4, 5),
        data_zaksiegowania=date(_ROK, 4, 5),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    zakup = _dziennik_z_pliku(wynik.sciezka_xml.read_bytes())[0]
    assert (zakup["D_4"], zakup["D_5"], zakup["D_7"]) == ("FZ/77", "Dowód zewnętrzny obcy", "2026-03-08")


def test_sciezka_z_baza_generuje_plik_zgodny_z_xsd_i_podgladem(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    # Plik powstał na dysku i jest tym, co zwrócił generator.
    assert wynik.sciezka_xml.is_file()
    assert wynik.sciezka_xml.read_bytes() == wynik.xml_bytes
    # Dokument przechodzi schemat MF, a nie tylko własny walidator.
    wynik_xsd = WalidatorXSD(SCHEMAT).waliduj(wynik.xml_bytes)
    assert wynik_xsd.ok, wynik_xsd.bledy
    # Konto 860 po zamknięciu okresu ma obroty przeksięgowania, więc wchodzi do
    # ZOiS ze znacznikiem przypisanym w planie kont i nie zostaje pominięte.
    from lxml import etree

    zois = {}
    for el in etree.fromstring(wynik.xml_bytes).iter():
        if isinstance(el.tag, str) and etree.QName(el).localname == "ZOiS7":
            pola = {etree.QName(c).localname: c.text for c in el}
            zois[pola["S_1"]] = pola["S_12_1"]
    assert zois.get("860") == "BPAVI", zois
    # Dwa dekrety testowe i dekret przeksięgowania wyniku z zamknięcia okresu:
    # wszystkie trafiają do dziennika i do pliku, więc liczymy z danych.
    assert len(wynik.dane.dzienniki) == 3
    # D_1 w pliku numerowane od 1 po kolei; numer dekretu z bazy idzie do D_10.
    dzienniki_xml = [
        {etree.QName(c).localname: c.text for c in el}
        for el in etree.fromstring(wynik.xml_bytes).iter()
        if isinstance(el.tag, str) and etree.QName(el).localname == "Dziennik"
    ]
    assert [d["D_1"] for d in dzienniki_xml] == ["1", "2", "3"]
    # Opisy dwóch dekretów znamy z fixtury ("Zakup usług", "Sprzedaż usług"); numer z bazy
    # musi być przed nimi. Trzeci dekret (przeksięgowanie) ma opis z `zamknij_okres`, więc
    # jego treść sprawdza tylko kształt "nr <numer>: ".
    opisy = [d["D_10"] for d in dzienniki_xml]
    assert opisy[0] == f"nr {wynik.dane.dzienniki[0].numer}: Zakup usług", opisy
    assert opisy[1] == f"nr {wynik.dane.dzienniki[1].numer}: Sprzedaż usług", opisy
    assert opisy[2].startswith(f"nr {wynik.dane.dzienniki[2].numer}: "), opisy
    zapisy_w_pliku = sum(len(d.zapisy) for d in wynik.dane.dzienniki)
    assert any(z.konto == "860" for d in wynik.dane.dzienniki for z in d.zapisy)
    # Podgląd czyta z pliku te same liczby, które generator policzył z ksiąg.
    podglad = uslugi_jpk_kr_pd.podglad_zapisanego(cfg, conn, okres_id)
    assert podglad.liczba_dekretow == len(wynik.dane.dzienniki)
    assert podglad.liczba_zapisow == zapisy_w_pliku
    assert podglad.niezgodnosci == ()
    assert podglad.kod_urzedu == cfg.kod_urzedu_skarbowego


def _dodaj_bilans_otwarcia_testowy(conn, kontekst, okres_id) -> None:
    """Bilans otwarcia 500,00 (kasa 100 Wn / kapitał 800 Ma). Dekret rodzaju
    `bilans_otwarcia` nie wchodzi do dziennika, ale wchodzi do BO w ZOiS."""
    ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            ksiegi.PozycjaBilansuOtwarcia(konto_numer="100", strona="Wn", kwota=Decimal("500.00")),
            ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("500.00")),
        ],
    )


def _wiersze_zois(xml: bytes) -> dict[str, dict[str, str]]:
    """ZOiS7 z pliku jako {konto: {pole: wartość}}. Czyta z XML, nie z obiektów."""
    wynik: dict[str, dict[str, str]] = {}
    for el in etree.fromstring(xml).iter():
        if isinstance(el.tag, str) and etree.QName(el).localname == "ZOiS7":
            pola = {etree.QName(c).localname: c.text for c in el}
            wynik[pola["S_1"]] = pola
    return wynik


def _ctrl(xml: bytes) -> dict[str, str]:
    ctrl = next(el for el in etree.fromstring(xml) if etree.QName(el).localname == "Ctrl")
    return {etree.QName(c).localname: c.text for c in ctrl}


def test_bilans_otwarcia_i_zamkniecie_daja_salda_zgodne_z_reczna_kontrola(spolka_jpk):
    """Scenariusz z recenzji, liczby policzone RĘCZNIE, nie z kodu:
      BO: 100 Wn 500,00, 800 Ma 500,00.
      zakup: 400 Wn 123,00 / 100 Ma 123,00.
      sprzedaż: 100 Wn 1000,00 / 700 Ma 1000,00.
      zamknięcie: 700 Wn 1000,00 / 400 Ma 123,00 / 860 Ma 877,00.
    Kontrola: Wn ogółem = Ma ogółem = 2623,00 (BO 500 + 123 + 1000 + 1000).
    ZOiS: 100 BO Wn 500, obroty Wn 1000 Ma 123, saldo Wn 1377;
          800 BO Ma 500, saldo Ma 500; 400 i 700 saldo 0; 860 obroty Ma 877, saldo Ma 877.
    Ctrl: C_1=3 dekrety, C_2=2123,00 (123+1000+1000), C_3=7 zapisów, C_4=C_5=2123,00."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_bilans_otwarcia_testowy(conn, kontekst, okres_id)
    _dodaj_dekrety_testowe(conn, kontekst)
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA
    )

    zois = _wiersze_zois(wynik.xml_bytes)
    assert zois["100"]["S_4"] == "500.00" and zois["100"]["S_5"] == "0.00"
    assert zois["100"]["S_6"] == "1000.00" and zois["100"]["S_7"] == "123.00"
    assert zois["100"]["S_8"] == "1000.00" and zois["100"]["S_9"] == "123.00"
    assert zois["100"]["S_10"] == "1377.00" and zois["100"]["S_11"] == "0.00"
    assert zois["800"]["S_4"] == "0.00" and zois["800"]["S_5"] == "500.00"
    assert zois["800"]["S_10"] == "0.00" and zois["800"]["S_11"] == "500.00"
    assert zois["400"]["S_10"] == "0.00" and zois["400"]["S_11"] == "0.00"
    assert zois["700"]["S_10"] == "0.00" and zois["700"]["S_11"] == "0.00"
    assert zois["860"]["S_7"] == "877.00" and zois["860"]["S_11"] == "877.00"

    ctrl = _ctrl(wynik.xml_bytes)
    assert ctrl["C_1"] == "3"
    assert ctrl["C_2"] == "2123.00"
    assert ctrl["C_3"] == "7"
    assert ctrl["C_4"] == "2123.00"
    assert ctrl["C_5"] == "2123.00"


def _odmowa_bez_skutku(cfg, conn, okres_id, kod: str) -> None:
    """Odmowa generatora: wskazany kod, brak pliku i brak nowego wpisu w dzienniku."""
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA,
        )
    assert blad.value.kod == kod, (blad.value.kod, str(blad.value))
    katalog = cfg.sciezka("biezace") / str(_ROK) / "jpk"
    pliki = list(katalog.glob("JPK_KR_PD_*.xml")) if katalog.exists() else []
    assert pliki == [], pliki
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_zakres_niepotwierdzony_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    # Bez potwierdzenia Załącznika nr 3 generator nie wie, czy pasuje. CIT estoński nie wymaga
    # potwierdzenia: jest w kartotece CIT, a plik niesie z niej Znacznik_EST.
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    uslugi_jpk_kr_pd.potwierdz_zera(
        cfg, conn, okres_id, list(kr_pd.POLA_RPD), kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_zakres_niepotwierdzony")


def test_cit_estonski_nie_jest_juz_zakresem_do_potwierdzenia(spolka_jpk):
    """CIT estoński wykrywa program z kartoteki CIT (Znacznik_EST), więc ręczne potwierdzenie nie istnieje."""
    cfg, conn, okres_id = spolka_jpk
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk_kr_pd.potwierdz_zakres(
            cfg, conn, okres_id, ["cit_estonski"], kontekst=kontekst_testowy(_KONTEKST_TESTU)
        )
    assert blad.value.kod == "ksiegi.jpk_kr_pd_nieznany_zakres"


def test_ryczalt_w_kartotece_daje_znacznik_est_w_pliku(spolka_jpk):
    """Spółka na ryczałcie od dochodów spółek: `Znacznik_EST` = 1 w danych podmiotu, plik przechodzi XSD."""
    cfg, conn, okres_id = spolka_jpk
    podatki_cit.ustal_profil(
        conn, obowiazuje_od=date(_ROK, 1, 1), status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna", podstawa="ZAW-RD z 20.01.2027: art. 28j ust. 1 pkt 7",
    )
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    uslugi_jpk_kr_pd.potwierdz_zakres(
        cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA
    )

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    assert wynik.xml_bytes.count(b"<Znacznik_EST>1</Znacznik_EST>") == 1


def test_cit_na_zasadach_ogolnych_nie_daje_znacznika_est(spolka_jpk):
    """Spółka z profilem CIT innym niż ryczałt (`pozostaly`): plik bez `Znacznik_EST`, a nie każda obecność profilu."""
    cfg, conn, okres_id = spolka_jpk
    podatki_cit.ustal_profil(
        conn, obowiazuje_od=date(_ROK, 1, 1), status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna", podstawa="Dane testowe: CIT na zasadach ogólnych",
    )
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    uslugi_jpk_kr_pd.potwierdz_zakres(
        cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA
    )

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    assert b"Znacznik_EST" not in wynik.xml_bytes


def test_nieznany_zakres_odmawia_przy_potwierdzeniu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk_kr_pd.potwierdz_zakres(
            cfg, conn, okres_id, ["wymyslony"], kontekst=kontekst_testowy(_KONTEKST_TESTU)
        )
    assert blad.value.kod == "ksiegi.jpk_kr_pd_nieznany_zakres"


def _liczba_dziennika(conn, operacja: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def test_obca_baza_nie_zapisuje_zakresu_w_dzienniku(spolka_jpk):
    # Config spółki A, a w kontekście NIP innej spółki: zapis do cudzej bazy odmawia przed wpisem.
    cfg, conn, okres_id = spolka_jpk
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    przed = _liczba_dziennika(conn, "jpk.kr_pd.potwierdz_zakres")
    with pytest.raises(BazaError) as blad:
        uslugi_jpk_kr_pd.potwierdz_zakres(
            cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst_testowy(_KONTEKST_TESTU, nip="1111111111")
        )
    assert blad.value.kod == "baza.niezgodny_podmiot"
    assert _liczba_dziennika(conn, "jpk.kr_pd.potwierdz_zakres") == przed


def test_obca_baza_nie_generuje_pliku_ani_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    with pytest.raises(BazaError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU, nip="1111111111"),
            data_wytworzenia=DATA_WYTWORZENIA,
        )
    assert blad.value.kod == "baza.niezgodny_podmiot"
    katalog = cfg.sciezka("biezace") / str(_ROK) / "jpk"
    assert (list(katalog.glob("JPK_KR_PD_*.xml")) if katalog.exists() else []) == []
    assert _liczba_dziennika(conn, "jpk.kr_pd.generuj") == 0


def test_wpis_zakresu_niesie_koperte_polecenia_w_dzienniku(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    kontekst = kontekst_testowy("potwierdzenie z testu koperty")
    uslugi_jpk_kr_pd.potwierdz_zakres(cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst)
    wiersz = conn.execute(
        "SELECT command_id, source, reason FROM dziennik_zdarzen WHERE operacja = ?",
        ("jpk.kr_pd.potwierdz_zakres",),
    ).fetchone()
    assert tuple(wiersz) == (kontekst.command_id, "test", "potwierdzenie z testu koperty")


def _rpd_z_xml(xml: bytes) -> dict[str, str]:
    """Pola RPD z pliku, czytane z XML (K_1..K_8 jako tekst, tak jak w pliku)."""
    korzen = etree.fromstring(xml)
    rpd = next(el for el in korzen if etree.QName(el).localname == "RPD")
    return {etree.QName(pole).localname: pole.text for pole in rpd}


def test_rpd_z_ewidencji_trafia_do_pol_xml_z_reczna_suma(spolka_jpk):
    # Kwoty policzone RĘCZNIE z korekt wpisanych do ewidencji (zł):
    #   nkup 6000,00 + 4000,00 = 10000,00 -> K_4 (dwa wpisy, więc także sumowanie)
    #   przychód niepodatkowy 2500,50 -> K_2
    #   przychód podatkowy spoza ksiąg 750,25 -> K_7
    #   koszt podatkowy spoza ksiąg 400,00 -> K_8
    #   K_1, K_3, K_5, K_6 bez wpisów w ewidencji: zero, potwierdzone w dzienniku.
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    for rodzaj, kwota in (
        ("nkup", "6000.00"),
        ("nkup", "4000.00"),
        ("przychod_niepodatkowy", "2500.50"),
        ("przychod_podatkowy_spoza_ksiag", "750.25"),
        ("koszt_podatkowy_spoza_ksiag", "400.00"),
    ):
        podatki_cit.zapisz_roznice(
            conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj=rodzaj,
            kwota=Decimal(kwota), opis=f"Wpis testowy: {rodzaj}",
            charakter="przejsciowy" if rodzaj == "przychod_niepodatkowy" else None,
            podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
        )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    uslugi_jpk_kr_pd.potwierdz_zera(cfg, conn, okres_id, ["K_1", "K_3", "K_5", "K_6"], kontekst=kontekst)
    uslugi_jpk_kr_pd.potwierdz_zakres(cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst)

    wynik = uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA)

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    assert _rpd_z_xml(wynik.xml_bytes) == {
        "K_1": "0.00", "K_2": "2500.50", "K_3": "0.00", "K_4": "10000.00",
        "K_5": "0.00", "K_6": "0.00", "K_7": "750.25", "K_8": "400.00",
    }


def test_potwierdzenie_zera_odmawia_dla_pola_z_kwota(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    podatki_cit.zapisz_roznice(
        conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj="nkup",
        kwota=Decimal("10000.00"), opis="Wpis testowy: nkup",
        podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    przed = _liczba_dziennika(conn, "jpk.kr_pd.potwierdz_zera")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk_kr_pd.potwierdz_zera(cfg, conn, okres_id, ["K_4"], kontekst=kontekst)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_potwierdzenie_niezerowe"
    assert _liczba_dziennika(conn, "jpk.kr_pd.potwierdz_zera") == przed


def test_amortyzacja_w_obu_kierunkach_i_ewidencja_w_k5_k8(spolka_jpk, monkeypatch):
    # Amortyzacja liczy się z kartoteki środków trwałych, a ta jest poza tym testem, więc
    # `korekty_amortyzacji` podmieniono na dwie korekty: zwiększającą 1234,00 zł (K_5) i
    # zmniejszającą 300,00 zł (K_8). Koszt spoza ksiąg 400,00 zł też idzie do K_8: 300 + 400 = 700,00.
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    podatki_cit.zapisz_roznice(
        conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj="koszt_podatkowy_spoza_ksiag",
        kwota=Decimal("400.00"), opis="Wpis testowy: koszt spoza ksiąg",
        podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)

    def amortyzacja(_conn, *, okres, na_dzien):
        return (
            podatki_cit.KorektaDochodu(
                rodzaj=podatki_cit.RODZAJ_AMORTYZACJA, kierunek="zwieksza", kwota_grosze=123400,
                opis="amortyzacja bilansowa wyższa", podstawa_prawna="dane testowe", roznica_id=None,
            ),
            podatki_cit.KorektaDochodu(
                rodzaj=podatki_cit.RODZAJ_AMORTYZACJA, kierunek="zmniejsza", kwota_grosze=30000,
                opis="amortyzacja podatkowa wyższa", podstawa_prawna="dane testowe", roznica_id=None,
            ),
        )

    monkeypatch.setattr(podatki_cit, "korekty_amortyzacji", amortyzacja)
    uslugi_jpk_kr_pd.potwierdz_zera(
        cfg, conn, okres_id, ["K_1", "K_2", "K_3", "K_4", "K_6", "K_7"], kontekst=kontekst
    )
    uslugi_jpk_kr_pd.potwierdz_zakres(cfg, conn, okres_id, ["zalacznik_3"], kontekst=kontekst)

    wynik = uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA)

    assert _rpd_z_xml(wynik.xml_bytes) == {
        "K_1": "0.00", "K_2": "0.00", "K_3": "0.00", "K_4": "0.00",
        "K_5": "1234.00", "K_6": "0.00", "K_7": "0.00", "K_8": "700.00",
    }


def test_konto_bez_znacznika_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    # Konto 400 (zakup idzie na Wn 400) traci znacznik: generator ma odmówić,
    # a nie zgadywać mapowanie. Odmowa dotyczy kont z obrotami, bo tylko one
    # dostają wiersz ZOiS i pole S_12_1; znacznik konta bez obrotów nie trafia
    # do pliku, więc jego brak nie może blokować generowania.
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    ksiegi.ustaw_znacznik_jpk_kr(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), numer="400", znacznik=None)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_brak_znacznika")


def test_znacznik_spoza_slownika_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    ksiegi.ustaw_znacznik_jpk_kr(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), numer="400", znacznik="NIEMA_TAKIEGO")
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_znacznik_spoza_slownika")


def test_okres_otwarty_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_okres_otwarty")


def test_drugi_okres_przenosi_salda_zamkniecia_i_przechodzi_xsd(spolka_jpk):
    # Liczby policzone RĘCZNIE. Okres 2026 jak w teście zgodności z ręczną kontrolą:
    # saldo zamknięcia: 100 Wn 500 - 123 + 1000 = 1377 Wn, 800 Ma 500, 860 Ma 877,
    # 400 i 700 zero. Okres 2027: wpłata na kapitał 100 Wn 200 / 800 Ma 200.
    # BO okresu 2027 to saldo zamknięcia 2026, a obroty to tylko ruchy 2027.
    cfg, conn, okres_2026 = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_bilans_otwarcia_testowy(conn, kontekst, okres_2026)
    _dodaj_dekrety_testowe(conn, kontekst)
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _potwierdz_wszystkie_zera(cfg, conn, okres_2026)
    uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_2026, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA
    )

    okres_2027 = ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Wpłata na kapitał",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("200.00")),
            PozycjaDekretu(konto_numer="800", strona="Ma", kwota=Decimal("200.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2027)
    _potwierdz_wszystkie_zera(cfg, conn, okres_2027)
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_2027, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA
    )

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    zois = _wiersze_zois(wynik.xml_bytes)
    assert zois["100"]["S_4"] == "1377.00" and zois["100"]["S_6"] == "200.00"
    assert zois["800"]["S_5"] == "500.00" and zois["800"]["S_7"] == "200.00"
    assert zois["860"]["S_5"] == "877.00"
    assert uslugi_jpk_kr_pd.podglad_zapisanego(cfg, conn, okres_2027).niezgodnosci == ()


def test_najdalszy_koniec_okresu_pierwszy_z_drugiej_polowy_roku_do_konca_nastepnego():
    # Ręcznie: pierwszy okres od 1.07.2026 łączy się z 2027 r., więc kończy się 31.12.2027
    # (art. 3 ust. 1 pkt 9 ustawy o rachunkowości). Pierwszy od 1.01 to 12 miesięcy.
    # Kolejny okres od 1.07.2027 to 12 miesięcy: 30.06.2028.
    assert kr_pd._najdalszy_koniec_okresu(date(2026, 7, 1), pierwszy=True) == date(2027, 12, 31)
    assert kr_pd._najdalszy_koniec_okresu(date(2026, 1, 1), pierwszy=True) == date(2026, 12, 31)
    assert kr_pd._najdalszy_koniec_okresu(date(2027, 7, 1), pierwszy=False) == date(2028, 6, 30)


def test_okres_dluzszy_niz_rok_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    # Okres 2026 ma 12 miesięcy. Granice zmieniamy PRZED zamknięciem: trigger 0036 blokuje
    # zmianę granic okresu zamkniętego. Na otwartym okresie nie ma nakładania (jeden okres).
    conn.execute("UPDATE okres_obrotowy SET data_do = ? WHERE id = ?", (date(2027, 6, 30).isoformat(), okres_id))
    conn.commit()
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_okres_dluzszy_niz_rok")


def test_jpk_kr_pd_pierwszy_okres_dluzszy_niz_12_miesiecy_konczy_sie_z_koncem_nastepnego_roku(tmp_path):
    """Pierwszy okres od 1.07.2026 (druga połowa roku, bez wcześniejszych okresów) może trwać ponad 12 miesięcy tylko do
    31.12.2027. Ręcznie: 1.07.2026–31.07.2027 to 13 miesięcy, a 1.07.2026–15.12.2027 to 17 miesięcy i 15 dni, obie odmawiają.
    Sprawdzenie długości idzie przed dekretami, więc wystarczy pusta baza."""
    conn = db.polacz(tmp_path / "kr_pd.db")
    db.migruj(conn)
    try:
        okres = ksiegi_model.OkresObrotowy(
            id=1, nazwa="18 miesięcy", data_od=date(2026, 7, 1), data_do=date(2027, 12, 31), status="zamkniety",
        )
        kr_pd._sprawdz_okres(conn, okres)
        for koniec in (date(2027, 7, 31), date(2027, 12, 15)):
            with pytest.raises(KsiegiError) as blad:
                kr_pd._sprawdz_okres(conn, replace(okres, data_do=koniec))
            assert blad.value.kod == "ksiegi.jpk_kr_pd_okres_dluzszy_niz_rok"
    finally:
        conn.close()


def test_okres_skrocony_likwidacja_do_29_09_przechodzi_jpk_kr_pd(tmp_path):
    """Pierwszy okres 1.07.2026-31.12.2027 (druga połowa roku, 18 miesięcy) skraca otwarcie likwidacji 30.09.2027
    do 29.09.2027. Koniec wyznacza zamknięcie ksiąg, a nie koniec roku następnego, więc JPK_KR_PD za ten okres
    powstaje i przechodzi XSD. Ten sam przedział bez likwidacji odmawia w następnym teście."""
    cfg, conn, okres_id = _zaloz_spolke_jpk(
        tmp_path / "spolka",
        data_rozpoczecia=date(2026, 7, 1),
        okres_od=date(2026, 7, 1),
        okres_do=date(2027, 12, 31),
        nazwa="1.07.2026-31.12.2027",
        podstawa=_PODSTAWA_PIERWSZEGO_OKRESU,
    )
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    uslugi_likwidacja.otworz(
        cfg, conn, kontekst,
        data_tekst="2027-09-30", podstawa="uchwała nr 2/2027 Zgromadzenia Wspólników", dzis=date(2027, 9, 30),
    )
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 8, 15),
        data_zaksiegowania=date(2026, 8, 15),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA,
    )

    assert wynik.sciezka_xml.is_file()
    assert kr_pd.podglad(wynik.xml_bytes).okres_do == "2027-09-29"
    assert WalidatorXSD(SCHEMAT).waliduj(wynik.xml_bytes).ok
    conn.close()


def test_okres_1_07_2026_do_29_09_2027_bez_likwidacji_odmawia(tmp_path):
    """Ten sam przedział bez otwarcia likwidacji: nic nie skraca okresu do 29.09, więc obowiązuje równość z końcem
    roku następnego (31.12.2027) i JPK_KR_PD odmawia. Okres z bazy jest tu podmieniony na 29.09 i zamknięty."""
    cfg, conn, okres_id = _zaloz_spolke_jpk(
        tmp_path / "spolka",
        data_rozpoczecia=date(2026, 7, 1),
        okres_od=date(2026, 7, 1),
        okres_do=date(2027, 12, 31),
        nazwa="1.07.2026-31.12.2027",
        podstawa=_PODSTAWA_PIERWSZEGO_OKRESU,
    )
    okres = replace(ksiegi_model.okres_po_id(conn, okres_id), data_do=date(2027, 9, 29), status="zamkniety")
    with pytest.raises(KsiegiError) as blad:
        kr_pd._sprawdz_okres(conn, okres)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_okres_dluzszy_niz_rok"
    conn.close()


def _okres_17_miesiecy_do_15_12_2027(katalog: Path, *, podstawa: str | None):
    """Pierwszy okres 1.07.2026–15.12.2027 (17 miesięcy i 15 dni) z dekretem, zamknięty. Koniec w połowie miesiąca
    ustawia zapisana podstawa zamknięcia ksiąg, a nie likwidacja. Zwraca (cfg, conn, okres_id)."""
    cfg, conn, okres_id = _zaloz_spolke_jpk(
        katalog,
        data_rozpoczecia=date(2026, 7, 1),
        okres_od=date(2026, 7, 1),
        okres_do=date(2027, 12, 31),
        nazwa="1.07.2026-15.12.2027",
        podstawa=_PODSTAWA_PIERWSZEGO_OKRESU,
    )
    conn.execute(
        "UPDATE okres_obrotowy SET data_do = ?, podstawa_zamkniecia = ? WHERE id = ?",
        (date(2027, 12, 15).isoformat(), podstawa, okres_id),
    )
    conn.commit()
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 8, 15),
        data_zaksiegowania=date(2026, 8, 15),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    return cfg, conn, okres_id


def test_okres_17_miesiecy_z_podstawa_przeksztalcenia_przechodzi_jpk_kr_pd(tmp_path):
    """Pierwszy okres 1.07.2026–15.12.2027 skrócony przekształceniem przechodzi JPK_KR_PD: przyczyna zamknięcia ksiąg
    zwalnia z równości z końcem roku następnego. Górna granica 31.12.2027 zostaje, więc 31.01.2028 odmawia. Ręcznie:
    1.07.2026–15.12.2027 to 17 miesięcy i 15 dni, a najdalej wolno do 31.12.2027."""
    cfg, conn, okres_id = _okres_17_miesiecy_do_15_12_2027(tmp_path / "spolka", podstawa="przeksztalcenie")

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA,
    )

    assert kr_pd.podglad(wynik.xml_bytes).okres_do == "2027-12-15"
    assert WalidatorXSD(SCHEMAT).waliduj(wynik.xml_bytes).ok
    poza_granica = replace(ksiegi_model.okres_po_id(conn, okres_id), data_do=date(2028, 1, 31))
    with pytest.raises(KsiegiError) as blad:
        kr_pd._sprawdz_okres(conn, poza_granica)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_okres_dluzszy_niz_rok"
    conn.close()


def test_okres_17_miesiecy_bez_podstawy_odmawia_jpk_kr_pd(tmp_path):
    """Ten sam okres 1.07.2026–15.12.2027 bez podstawy zamknięcia: nic go nie skraca, więc obowiązuje równość
    z końcem roku następnego (31.12.2027) i JPK_KR_PD odmawia przed zapisem pliku i wpisu w dzienniku."""
    cfg, conn, okres_id = _okres_17_miesiecy_do_15_12_2027(tmp_path / "spolka", podstawa=None)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_okres_dluzszy_niz_rok")
    conn.close()


def _dokument_z_nip(conn, nip: str) -> int:
    """Dokument sprzedaży z NIP-em kontrahenta, wstawiony wprost (jak w `test_ksiegi_dekretacja`)."""
    cur = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, sciezka, zrodlo, data_dokumentu) "
        "VALUES ('faktura_sprzedazy', 'FV/2026/1', ?, '20_BIEZACE/FV_2026_1.xml', 'wystawienie', '2026-03-10')",
        (nip,),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def test_opis_z_numerem_ponad_512_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    # Ograniczenie 512 dotyczy opisu z dopisanym numerem dekretu ("nr N: "), nie samego opisu.
    # Opis 510 znaków z numerem wychodzi ponad limit, więc odmowa ma być przed zapisem.
    cfg, conn, okres_id = spolka_jpk
    # Zatwierdzony dekret nie da się zmienić UPDATE-em (trigger z 0033), więc opis 510 znaków
    # idzie od razu przy księgowaniu, w otwartym okresie.
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="x" * 510,
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
        ],
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_opis_za_dlugi")


def test_nip_kontrahenta_spoza_wzorca_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    # NIP z zerem na początku nie jest polskim NIP-em wg TNrNIP. Odmowa ma wskazać dekret.
    cfg, conn, okres_id = spolka_jpk
    dokument_id = _dokument_z_nip(conn, "0123456789")
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="Zakup od kontrahenta",
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
        ],
        dokument_id=dokument_id,
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_nip_kontrahenta_zly")


KONTRAHENT_NIP = "1111111111"
NR_KSEF = "1111111111-20260305-AB12CD-34EF56-7F"


def _dokument_faktury(conn, nr_ksef: str | None) -> int:
    """Faktura z NIP-em kontrahenta; data dokumentu 5.03.2026 inna niż data operacji 10.03.2026."""
    cur = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, nr_ksef, sciezka, zrodlo, data_dokumentu) "
        "VALUES ('faktura_sprzedazy', 'FS/2026/7', ?, ?, '20_BIEZACE/FS_2026_7.xml', 'wystawienie', '2026-03-05')",
        (KONTRAHENT_NIP, nr_ksef),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _dekret_z_faktury(conn, dokument_id: int) -> None:
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_operacji=date(_ROK, 3, 10),
        data_zaksiegowania=date(_ROK, 3, 10),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("123.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("123.00")),
        ],
        dokument_id=dokument_id,
    )


def test_dekret_z_faktury_niesie_nip_numer_ksef_i_daty_do_pliku(spolka_jpk):
    # Policzone RĘCZNIE z faktury i dekretu: D_3 i T_1 = NIP kontrahenta 1111111111, D_4 = FS/2026/7,
    # D_5 = Faktura, D_6 (data operacji) = 2026-03-10, D_7 (data dokumentu) = 2026-03-05, D_11 = 123,00 zł,
    # D_12 = numer KSeF z faktury. Daty różne, więc zamiana D_6 z D_7 wychodzi na jaw.
    cfg, conn, okres_id = spolka_jpk
    _dekret_z_faktury(conn, _dokument_faktury(conn, NR_KSEF))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)

    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA
    )

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    korzen = etree.fromstring(wynik.xml_bytes)
    dziennik = korzen.find(f"{{{kr_pd.TNS}}}Dziennik")
    pola = {etree.QName(el).localname: el.text for el in dziennik if etree.QName(el).localname.startswith("D_")}
    assert pola["D_3"] == KONTRAHENT_NIP
    assert pola["D_4"] == "FS/2026/7"
    assert pola["D_5"] == "Faktura"
    assert pola["D_6"] == "2026-03-10"
    assert pola["D_7"] == "2026-03-05"
    assert pola["D_11"] == "123.00"
    assert pola["D_12"] == NR_KSEF
    assert korzen.find(f"{{{kr_pd.TNS}}}Kontrahent").findtext(f"{{{kr_pd.TNS}}}T_1") == KONTRAHENT_NIP


def test_faktura_bez_numeru_ksef_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dekret_z_faktury(conn, _dokument_faktury(conn, None))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_brak_nr_ksef")


def test_zly_numer_ksef_odmawia_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dekret_z_faktury(conn, _dokument_faktury(conn, "NIE-JEST-NUMEREM-KSEF"))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_bez_skutku(cfg, conn, okres_id, "ksiegi.jpk_kr_pd_nr_ksef_zly")


def test_zera_bez_potwierdzenia_odmawiaja_bez_pliku_i_bez_wpisu(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU))

    assert blad.value.kod == "ksiegi.jpk_kr_pd_zera_bez_potwierdzenia"
    # Skutek, nie komunikat: żadnego pliku i żadnego nowego wpisu w dzienniku.
    katalog = cfg.sciezka("biezace") / str(_ROK) / "jpk"
    pliki = list(katalog.glob("JPK_KR_PD_*.xml")) if katalog.exists() else []
    assert pliki == [], pliki
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_przerwany_zapis_nie_obcina_poprzedniego_pliku(spolka_jpk, monkeypatch):
    # `os.replace` pada po zapisie tymczasowym: stary plik zostaje, plik tymczasowy znika, a bajty czekają w kolejce.
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    bajty_przed = pierwszy.sciezka_xml.read_bytes()

    def padnij(zrodlo, cel):
        raise OSError("przerwano")

    monkeypatch.setattr(core_pliki.os, "replace", padnij)
    with pytest.raises(PlikWynikuError, match="przerwano"):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, nadpisz=True,
        )
    assert pierwszy.sciezka_xml.read_bytes() == bajty_przed
    katalog = pierwszy.sciezka_xml.parent
    assert list(katalog.glob(f".{pierwszy.sciezka_xml.name}.*.tmp")) == []
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0] == 1


def test_plik_juz_istnieje_odmawia_bez_nadpisz_i_nie_rusza_pliku(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    bajty_przed = pierwszy.sciezka_xml.read_bytes()
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=datetime(2026, 3, 1, 9, 0, 0, tzinfo=UTC),
        )

    assert blad.value.kod == "ksiegi.jpk_kr_pd_plik_istnieje"
    # Plik bez zmian i brak wpisu o nadpisaniu.
    assert pierwszy.sciezka_xml.read_bytes() == bajty_przed
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_lista_brakow_spolki_zawiera_pola_jpk_kr_pd(spolka_jpk):
    """Właściciel spółki ma dostać czynność dla siedziby już przy zakładaniu, a nie dopiero przy
    pierwszym pliku. Lista braków to ta sama odmowa, którą zwróci generator (sprawdzana wywołaniem właściwości).
    Osoba z configu jest potrzebna tylko dekretom bez własnej osoby (sprzed migracji 0182), więc nowa spółka
    nie ma jej na liście."""
    cfg, _conn, _okres_id = spolka_jpk
    etykiety = {etykieta for etykieta, _wlasciwosc in inicjacja._POLA_WYMAGANE_FORMY["sp_zoo"]}
    assert any("siedziba_" in e for e in etykiety)
    assert "[firma] osoba_odpowiedzialna" not in etykiety
    # Po uzupełnieniu w fixture'ze żadnego braku nie ma.
    assert inicjacja.braki_konfiguracji(cfg) == ()


def test_spolka_bez_siedziby_dostaje_czynnosc_na_liste_brakow(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "bez-siedziby",
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(_ROK, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    braki = inicjacja.braki_konfiguracji(cfg)
    assert any("siedziba_" in b for b in braki), braki
    assert "[firma] osoba_odpowiedzialna" not in braki, braki


def _zaksieguj_bez_osoby(cfg, conn, kontekst, *, data: date) -> int:
    """Dekret jak sprzed migracji 0182: osoba NULL. Trigger 0325 zamraża osobę dopiero po zatwierdzeniu
    (dekret roboczy wolno zmienić), więc NULL wpisujemy przed zatwierdzeniem."""
    with operacja(conn, kontekst), transakcja(conn):
        dekret_id = ksiegi_dziennik.utworz_dekret_roboczy(
            conn,
            data_operacji=data,
            data_zaksiegowania=data,
            opis="Zakup sprzed migracji 0182",
            pozycje=[
                PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("123.00")),
                PozycjaDekretu(konto_numer="100", strona="Ma", kwota=Decimal("123.00")),
            ],
        )
        conn.execute("UPDATE dekret SET osoba_odpowiedzialna = NULL WHERE id = ?", (dekret_id,))
    ksiegi.zatwierdz_dekret(cfg, conn, kontekst=kontekst, dekret_id=dekret_id)
    assert conn.execute("SELECT osoba_odpowiedzialna FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0] is None
    return dekret_id


def _zamknij_i_generuj(cfg, conn, okres_id):
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    return uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )


def _d_9_z_pliku(xml: bytes) -> list[str | None]:
    return [d["D_9"] for d in _dziennik_z_pliku(xml)]


def test_d_9_idzie_z_osoby_dekretu_a_nie_z_wartosci_configu(spolka_jpk):
    # Ręcznie: od 1.04.2026 osobą jest Ewa Nowa. Zakup 10.03 ma Annę Testową, sprzedaż 05.04 i przeksięgowanie
    # zamknięcia z datą 31.12 mają Ewę Nową. Config ma „Jan Testowy”, więc D_9 nie może z niego pochodzić.
    cfg, conn, okres_id = spolka_jpk
    osoba.ustal(conn, nazwa="Ewa Nowa", od=date(_ROK, 4, 1))
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))

    wynik = _zamknij_i_generuj(cfg, conn, okres_id)

    assert _d_9_z_pliku(wynik.xml_bytes) == ["Anna Testowa", "Ewa Nowa", "Ewa Nowa"]
    # Dziennik zdarzeń dostaje listę osób z pliku, a nie jedną wartość, która mówiłaby o jednej osobie.
    wpisy = core_dziennik.wpisy_encji(conn, encja=uslugi_jpk_kr_pd.ENCJA_PLIKU, encja_id=okres_id)
    assert len(wpisy) == 1
    assert json.loads(str(wpisy[0]["dane_po"]))["osoby_odpowiedzialne"] == ["Anna Testowa", "Ewa Nowa"]


def test_stary_dekret_z_nullem_bierze_osobe_z_configu(spolka_jpk):
    # Ręcznie: zakup 10.03 sprzed migracji 0182 ma NULL, więc D_9 = „Jan Testowy” z configu. Sprzedaż 05.04
    # i przeksięgowanie 31.12 mają osobę z tabeli: Anna Testowa.
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _zaksieguj_bez_osoby(cfg, conn, kontekst, data=date(_ROK, 3, 10))
    ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(_ROK, 4, 5),
        data_zaksiegowania=date(_ROK, 4, 5),
        opis="Sprzedaż usług",
        pozycje=[
            PozycjaDekretu(konto_numer="100", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )

    wynik = _zamknij_i_generuj(cfg, conn, okres_id)

    assert _d_9_z_pliku(wynik.xml_bytes) == ["Jan Testowy", "Anna Testowa", "Anna Testowa"]


def test_stary_dekret_bez_osoby_i_bez_configu_odmawia(spolka_jpk):
    # Dekret sprzed migracji 0182 w okresie wymaga osoby z configu. Pusty config to odmowa z kodem konfiguracji,
    # a nie plik z pustym D_9 i nie wartość zastępcza.
    cfg, conn, okres_id = spolka_jpk
    _zaksieguj_bez_osoby(cfg, conn, kontekst_testowy(_KONTEKST_TESTU), data=date(_ROK, 3, 10))
    cfg.dane_surowe["firma"]["osoba_odpowiedzialna"] = ""

    with pytest.raises(KonfiguracjaError) as blad:
        _zamknij_i_generuj(cfg, conn, okres_id)

    assert blad.value.kod == "konfiguracja.firma_osoba_odpowiedzialna"


def test_nowe_dekrety_bez_osoby_w_configu_przechodza(spolka_jpk):
    # Spółka z samymi dekretami po migracji 0182 nie potrzebuje osoby w configu: D_9 idzie z dekretów.
    cfg, conn, okres_id = spolka_jpk
    cfg.dane_surowe["firma"]["osoba_odpowiedzialna"] = ""
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))

    wynik = _zamknij_i_generuj(cfg, conn, okres_id)

    assert _d_9_z_pliku(wynik.xml_bytes) == ["Anna Testowa", "Anna Testowa", "Anna Testowa"]


def test_struktura_pliku_zgadza_sie_z_kolejnoscia_sekwencji_xsd(spolka_jpk):
    """Brak przykładowego XML w materiałach MF (broszura, errata, aktualizacja,
    schemat i wersja angielska nie zawierają `<JPK>`), więc zamiast przykładu
    sprawdzamy strukturę: kolejność najwyższego poziomu w pliku ma być zgodna
    z sekwencją `JPK` w XSD. Kolejność to to, czego walidator dokładnie pilnuje."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    from lxml import etree

    przestrzen = "http://jpk.mf.gov.pl/wzor/2024/09/04/09041/"
    korzen = etree.fromstring(wynik.xml_bytes)
    kolejnosc_pliku = [etree.QName(el).localname for el in korzen]
    # Kolejność najwyższego poziomu z sekwencji JPK w XSD (Naglowek, Podmiot1,
    # Kontrahent*, ZOiS, Dziennik+, Ctrl, RPD). Kontrahent i Dziennik bywają
    # powtarzane, więc porównujemy po zwięzłej postaci bez powtórzeń.
    zwiezla = []
    for nazwa in kolejnosc_pliku:
        if not zwiezla or zwiezla[-1] != nazwa:
            zwiezla.append(nazwa)
    # Dokument testowy nie ma kontrahentów z NIP, więc Kontrahent nie występuje.
    assert zwiezla == ["Naglowek", "Podmiot1", "ZOiS", "Dziennik", "Ctrl", "RPD"], zwiezla
    assert korzen.nsmap.get(None) == przestrzen


def test_konto_syntetyczne_bez_ruchu_w_okresie_nie_blokuje_zois(monkeypatch):
    """C030#8: konto 201 ma dawny zapis, więc jest w zestawieniu, ale w tym okresie nie ma BO,
    obrotów ani salda. Analityka 201.1 ma zakup 123,00 zł Wn, czyli 12300 groszy na Wn i w saldzie.
    Konto 201 bez ruchu nie jest kontem mieszanym i nie wymaga znacznika, więc nie blokuje ZOiS."""
    zero = Decimal("0")

    class _Zestawienie:
        wiersze = (
            obroty_salda.WierszZestawienia(
                konto_numer="201", konto_nazwa="Rozrachunki", bo_wn=zero, bo_ma=zero,
                obroty_wn=zero, obroty_ma=zero, saldo_wn=zero, saldo_ma=zero,
                obroty_wn_okres=zero, obroty_ma_okres=zero,
            ),
            obroty_salda.WierszZestawienia(
                konto_numer="201.1", konto_nazwa="Dostawca", bo_wn=zero, bo_ma=zero,
                obroty_wn=Decimal("123.00"), obroty_ma=zero,
                saldo_wn=Decimal("123.00"), saldo_ma=zero,
                obroty_wn_okres=Decimal("123.00"), obroty_ma_okres=zero,
            ),
        )

        def sprawdz(self) -> None:
            return None

    monkeypatch.setattr(
        kr_pd.obroty_salda, "zestawienie", lambda conn, *, okres, syntetycznie: _Zestawienie()
    )
    # W tym okresie 201 nie ma zapisów (premisa testu), więc nie wchodzi też z zapisów.
    monkeypatch.setattr(kr_pd, "_konta_z_zapisami", lambda conn, okres: frozenset())
    konta = {
        "201": {"numer_nadrzedny": None, "znacznik_jpk_kr": None},
        "201.1": {"numer_nadrzedny": "201", "znacznik_jpk_kr": "RPBVII"},
    }

    zois = kr_pd._zois(None, None, konta, frozenset({"RPBVII"}))

    assert [w.konto for w in zois] == ["201.1"]
    assert zois[0].nadrzedne == "201"
    assert zois[0].obroty_wn_grosze == 12300
    assert zois[0].saldo_wn_grosze == 12300


def _zestawienie_storna_na_analityce(
    *, obroty_syntetyki: Decimal, zapisane: frozenset[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Konto 402 (syntetyka) i 402.1 (analityka). Koszt 123,00 zł zaksięgowano omyłkowo na 402, wystornowano
    (Wn 402 -123,00 zł, więc obroty 402 zeszły do zera) i zaksięgowano na 402.1. `obroty_syntetyki` to
    obroty 402 przed storno-zerowaniem: zero, gdy storno zeszło do zera, 123,00 zł, gdy 402 ma własny ruch."""
    zero = Decimal("0")
    wn_402 = Decimal("123.00") if obroty_syntetyki else zero

    class _Zestawienie:
        wiersze = (
            obroty_salda.WierszZestawienia(
                konto_numer="402", konto_nazwa="Koszty", bo_wn=zero, bo_ma=zero,
                obroty_wn=wn_402, obroty_ma=wn_402 if wn_402 else zero,
                saldo_wn=zero, saldo_ma=zero,
                obroty_wn_okres=wn_402, obroty_ma_okres=wn_402 if wn_402 else zero,
            ),
            obroty_salda.WierszZestawienia(
                konto_numer="402.1", konto_nazwa="Analityka", bo_wn=zero, bo_ma=zero,
                obroty_wn=Decimal("123.00"), obroty_ma=zero,
                saldo_wn=Decimal("123.00"), saldo_ma=zero,
                obroty_wn_okres=Decimal("123.00"), obroty_ma_okres=zero,
            ),
        )

        def sprawdz(self) -> None:
            return None

    monkeypatch.setattr(
        kr_pd.obroty_salda, "zestawienie", lambda conn, *, okres, syntetycznie: _Zestawienie()
    )
    monkeypatch.setattr(kr_pd, "_konta_z_zapisami", lambda conn, okres: zapisane)


def test_storno_na_syntetyce_z_analityka_nie_blokuje_zois(monkeypatch):
    """Syntetyka 402 ma tylko dekret i jego storno (obroty zeszły do zera), a analityka 402.1 ma zapis.
    ZOiS odmawiał przez `konto_syntetyczne_z_zapisami`, choć nic nie zostało do przeniesienia. Teraz 402 wchodzi
    do ZOiS z zerami (Z_3 zapisu musi go wskazać), a 402.1 niesie saldo 123,00 zł = 12300 gr. Oba konta mają znacznik."""
    _zestawienie_storna_na_analityce(
        obroty_syntetyki=Decimal("0"), zapisane=frozenset({"402", "402.1"}), monkeypatch=monkeypatch
    )
    konta = {
        "402": {"numer_nadrzedny": None, "znacznik_jpk_kr": "RPBVII"},
        "402.1": {"numer_nadrzedny": "402", "znacznik_jpk_kr": None},
    }

    zois = kr_pd._zois(None, None, konta, frozenset({"RPBVII"}))

    assert [w.konto for w in zois] == ["402", "402.1"]
    assert [w.saldo_wn_grosze for w in zois] == [0, 12300]
    assert zois[1].nadrzedne == "402"


def test_syntetyka_z_wlasnym_ruchem_i_analityka_z_ruchem_nadal_odmawia(monkeypatch):
    """Ten sam układ, ale 402 ma własny ruch 123,00 zł. Zapisy na syntetyce i analityce naraz to nadal
    odmowa: ZOiS nie wie, na którym koncie zostaje saldo."""
    _zestawienie_storna_na_analityce(
        obroty_syntetyki=Decimal("123.00"), zapisane=frozenset({"402", "402.1"}), monkeypatch=monkeypatch
    )
    konta = {
        "402": {"numer_nadrzedny": None, "znacznik_jpk_kr": "RPBVII"},
        "402.1": {"numer_nadrzedny": "402", "znacznik_jpk_kr": None},
    }

    with pytest.raises(KsiegiError) as blad:
        kr_pd._zois(None, None, konta, frozenset({"RPBVII"}))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_konto_syntetyczne_z_zapisami"


def test_koszt_spoza_ksiag_bez_roku_idzie_do_k_8_z_ostrzezeniem(monkeypatch):
    """Nowy wpis kosztu bez roku to koszt nieujęty w księgach, więc idzie do K_8 z ostrzeżeniem, bez odmowy.
    Przychód z charakterem idzie do K_2 bez ostrzeżenia.
    Kwoty ręcznie: przychód przejściowy 500,00 zł = 50000 gr w K_2; koszt spoza ksiąg 123,00 zł = 12300 gr w K_8."""
    korekty = (
        SimpleNamespace(
            rodzaj="przychod_niepodatkowy", kierunek="zmniejsza", kwota_grosze=50000,
            charakter="przejsciowy", rok_ujecia_w_ksiegach=None,
        ),
        SimpleNamespace(
            rodzaj="koszt_podatkowy_spoza_ksiag", kierunek="zwieksza", kwota_grosze=12300,
            charakter=None, rok_ujecia_w_ksiegach=None,
        ),
    )
    monkeypatch.setattr(kr_pd.podatki_cit, "roznice_bez_odpowiedzi", lambda conn, *, okres_id: [])
    monkeypatch.setattr(
        kr_pd.podatki_cit,
        "dochod_podatkowy",
        lambda conn, *, okres, na_dzien: SimpleNamespace(korekty=korekty),
    )

    rpd, ostrzezenia = kr_pd._rpd(None, SimpleNamespace(id=1, nazwa="2026", data_do=date(_ROK, 12, 31)))

    assert rpd["K_2"] == 50000 and rpd["K_8"] == 12300
    assert [o.split(" ")[0] for o in ostrzezenia] == ["K_8"]


def test_wpis_bez_charakteru_zatrzymuje_rpd_zamiast_zgadywac_pola(monkeypatch):
    """Wpis sprzed migracji 0336 bez charakteru nie idzie do K_2 z ostrzeżeniem: program nie zgaduje pola dla
    urzędu. `_rpd` odmawia, podaje numer wpisu i polecenie odpowiedzi. Bez poprawki 500,00 zł trafiłoby do K_2."""
    wpis = SimpleNamespace(id=7, rodzaj="przychod_niepodatkowy")
    monkeypatch.setattr(kr_pd.podatki_cit, "roznice_bez_odpowiedzi", lambda conn, *, okres_id: [wpis])
    with pytest.raises(KsiegiError) as blad:
        kr_pd._rpd(None, SimpleNamespace(id=1, nazwa="2026", data_do=date(_ROK, 12, 31)))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_roznica_bez_odpowiedzi"
    assert "nr 7: przychód niepodatkowy bez charakteru" in str(blad.value)
    assert "cit roznica uzupelnij --id 7 --charakter trwaly" in str(blad.value)
    assert "„Uzupełnij odpowiedź…”" in str(blad.value)
    assert "„Zapisz odpowiedź”" in str(blad.value)
    assert "„Różnice”" in str(blad.value)
    assert "„Zestawienie roczne (dane do CIT-8)”" in str(blad.value)
    assert "„Pobierz zestawienie roczne”" in str(blad.value)
    assert "„Odpowiedź na wpis sprzed rozróżnienia”" in str(blad.value)


def test_komunikat_kosztu_bez_roku_podaje_oba_polecenia(monkeypatch):
    """Koszt bez odpowiedzi: program podaje rok (K_6) i nieujęcie w księgach (K_8), nie zgaduje jednego z nich."""
    wpis = SimpleNamespace(id=8, rodzaj="koszt_podatkowy_spoza_ksiag")
    monkeypatch.setattr(kr_pd.podatki_cit, "roznice_bez_odpowiedzi", lambda conn, *, okres_id: [wpis])
    with pytest.raises(KsiegiError) as blad:
        kr_pd._rpd(None, SimpleNamespace(id=1, nazwa="2026", data_do=date(_ROK, 12, 31)))
    assert "cit roznica uzupelnij --id 8 --rok-ujecia-w-ksiegach RRRR" in str(blad.value)
    assert "cit roznica uzupelnij --id 8 --nieujety-w-ksiegach" in str(blad.value)


def test_rpd_przychod_trwaly_idzie_do_k_1_a_koszt_z_rokiem_do_k_6_bez_ostrzezen(monkeypatch):
    """C030#6: przychód trwale zwolniony to K_1, koszt ujęty w księgach lat ubiegłych to K_6, a obie pozycje
    mają charakter, więc nie ma ostrzeżeń. Bez poprawki idą do K_2 i K_8 z ostrzeżeniami.
    Kwoty ręcznie: dywidenda 500,00 zł = 50000 gr w K_1; koszt 123,00 zł = 12300 gr w K_6 (rok ujęcia 2025)."""
    korekty = (
        SimpleNamespace(
            rodzaj="przychod_niepodatkowy", kierunek="zmniejsza", kwota_grosze=50000,
            charakter="trwaly", rok_ujecia_w_ksiegach=None,
        ),
        SimpleNamespace(
            rodzaj="koszt_podatkowy_spoza_ksiag", kierunek="zmniejsza", kwota_grosze=12300,
            charakter=None, rok_ujecia_w_ksiegach=2025,
        ),
    )
    monkeypatch.setattr(kr_pd.podatki_cit, "roznice_bez_odpowiedzi", lambda conn, *, okres_id: [])
    monkeypatch.setattr(
        kr_pd.podatki_cit, "dochod_podatkowy", lambda conn, *, okres, na_dzien: SimpleNamespace(korekty=korekty)
    )
    rpd, ostrzezenia = kr_pd._rpd(None, SimpleNamespace(id=1, nazwa="2026", data_do=date(_ROK, 12, 31)))

    assert rpd["K_1"] == 50000 and rpd["K_6"] == 12300
    assert rpd["K_2"] == 0 and rpd["K_8"] == 0
    assert ostrzezenia == []


def test_pole_korekty_rozdziela_k_1_i_k_6_wedlug_charakteru_i_roku():
    assert kr_pd._pole_korekty("przychod_niepodatkowy", "zmniejsza", "trwaly") == "K_1"
    assert kr_pd._pole_korekty("przychod_niepodatkowy", "zmniejsza", "przejsciowy") == "K_2"
    assert kr_pd._pole_korekty("przychod_niepodatkowy", "zmniejsza", None) == "K_2"
    assert kr_pd._pole_korekty("koszt_podatkowy_spoza_ksiag", "zmniejsza", None, 2025) == "K_6"
    assert kr_pd._pole_korekty("koszt_podatkowy_spoza_ksiag", "zmniejsza", None, None) == "K_8"


def test_najdalszy_koniec_okresu_po_zmianie_roku_i_przyjety_rok_od_poczatku():
    # Ręcznie: po zmianie roku od 1.01.2027 okres trwa najwyżej 23 miesiące, do 30.11.2028 (art. 8 ust. 3 CIT).
    assert kr_pd._najdalszy_koniec_okresu(date(2027, 1, 1), pierwszy=False, po_zmianie=True) == date(2028, 11, 30)
    # Okres 1.01.2027–31.03.2028 (15 miesięcy) mieści się w tym limicie.
    assert date(2028, 3, 31) <= kr_pd._najdalszy_koniec_okresu(date(2027, 1, 1), pierwszy=False, po_zmianie=True)
    # Przyjęty rok od 1.04: pierwszy okres od 1.10.2026 (druga połowa roku) łączy się z rokiem do 31.03.2028.
    assert kr_pd._najdalszy_koniec_okresu(
        date(2026, 10, 1), pierwszy=True, poczatek_roku=date(2026, 4, 1)
    ) == date(2028, 3, 31)
    # Od 1.07.2026 to pierwsza połowa przyjętego roku (od 1.04): zwykłe 12 miesięcy, do 30.06.2027.
    assert kr_pd._najdalszy_koniec_okresu(
        date(2026, 7, 1), pierwszy=True, poczatek_roku=date(2026, 4, 1)
    ) == date(2027, 6, 30)


def test_dodaj_miesiace_obcina_dzien_do_dlugosci_miesiaca():
    # Ręcznie: 31.01 + 1 miesiąc = 28.02.2027 (rok nieprzestępny); 29.02.2028 + 12 miesięcy = 28.02.2029.
    assert ksiegi_model.dodaj_miesiace(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert ksiegi_model.dodaj_miesiace(date(2028, 2, 29), 12) == date(2029, 2, 28)


def test_przychod_niepodatkowy_bez_charakteru_odmawia_bez_wiersza(spolka_jpk):
    _cfg, conn, okres_id = spolka_jpk
    with pytest.raises(NieprawidloweDaneError, match="trwaly"):
        podatki_cit.zapisz_roznice(
            conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj="przychod_niepodatkowy",
            kwota=Decimal("500.00"), opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        )
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == 0


def test_rok_ujecia_w_ksiegach_musi_byc_wczesniejszy_niz_okres(spolka_jpk):
    # Okres spółki zaczyna się 1 stycznia roku _ROK: rok ujęcia tego samego roku nie jest rokiem lat ubiegłych.
    _cfg, conn, okres_id = spolka_jpk
    with pytest.raises(NieprawidloweDaneError, match="musi być wcześniejszy"):
        podatki_cit.zapisz_roznice(
            conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj="koszt_podatkowy_spoza_ksiag",
            kwota=Decimal("123.00"), opis="Koszt", podstawa_prawna="art. 15 ust. 1 ustawy o CIT",
            rok_ujecia_w_ksiegach=_ROK,
        )


def test_okres_po_zmianie_roku_odmawia_poza_granicami_12_i_23_miesiecy(spolka_jpk):
    # Ręcznie: 1.01.2027–30.06.2027 to 6 miesięcy (nie więcej niż 12); 1.01.2027–31.12.2028 to 24 miesiące (ponad 23).
    _cfg, conn, _okres_id = spolka_jpk
    with pytest.raises(KsiegiError, match="najwyżej 23"):
        ksiegi_model.otworz_okres(
            conn, nazwa="po zmianie", data_od=date(2027, 1, 1), data_do=date(2027, 6, 30),
            podstawa="zmiana roku obrotowego", pierwszy_po_zmianie_roku=True,
        )
    with pytest.raises(KsiegiError, match="najwyżej 23"):
        ksiegi_model.otworz_okres(
            conn, nazwa="po zmianie", data_od=date(2027, 1, 1), data_do=date(2028, 12, 31),
            podstawa="zmiana roku obrotowego", pierwszy_po_zmianie_roku=True,
        )


_KOLUMNY_DEKRETU: dict[str, object] = {
    # Zapytanie `_dzienniki` zawsze zwraca `nr_w_dzienniku`; dekret 17 jest tu w dzienniku bez luk, więc 17.
    "dekret_id": 1, "numer": 17, "nr_w_dzienniku": 17, "data_operacji": "2026-03-12", "data_zaksiegowania": "2026-03-12",
    "dekret_opis": "Zapłata od odbiorcy", "osoba_odpowiedzialna": "Jan Testowy", "dokument_id": None, "typ_dowodu": None,
    "numer_dowodu": None, "data_dowodu": None,
    "dok_rodzaj": None, "numer_dokumentu": None, "data_dokumentu": None, "nr_ksef": None,
    "kontrahent_nip": None, "zrodlo": None, "wyciag_id": None, "wyciagi_n": 0,
    "wyciag_nr_ref": None, "wyciag_data": None,
    "fs_kod_kraju": None, "fs_rodzaj_id": None, "fs_status": None, "fs_offline_przypadek": None,
    "fz_zrodlo": None, "fz_kraj": None, "fz_nr_vat": None,
    "lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300, "zapis_opis": None,
}


def _wiersze_dekretu(*zapisy: dict[str, object], **wspolne: object) -> list[sqlite3.Row]:
    """Wiersze zapytania `_dzienniki` z literałów (`SELECT ? AS kolumna`), bez bazy spółki.
    `_dekret_kr` czyta wiersze po nazwach kolumn, więc test podaje dokładnie to, co zwróciłoby zapytanie."""
    polaczenie = sqlite3.connect(":memory:")
    polaczenie.row_factory = sqlite3.Row
    try:
        wiersze: list[sqlite3.Row] = []
        for zapis in zapisy:
            kolumny = {**_KOLUMNY_DEKRETU, **wspolne, **zapis}
            nazwy = ", ".join(f"? AS {nazwa}" for nazwa in kolumny)
            wiersze.append(polaczenie.execute(f"SELECT {nazwy}", tuple(kolumny.values())).fetchone())
        return wiersze
    finally:
        polaczenie.close()


def _brak_configu() -> str:
    raise AssertionError("config nie powinien być czytany: dekret ma własną osobę albo test nie dotyczy D_9")


def _dekret(wiersze: list[sqlite3.Row], osoba_domyslna: Callable[[], str] = _brak_configu) -> kr_pd.DekretKr:
    return kr_pd._dekret_kr(wiersze[0], wiersze, int(wiersze[0]["numer"]), date(2026, 3, 12), osoba_domyslna)


def test_d_9_z_dekretu_nie_czyta_configu_i_obcina_spacje():
    # Ręcznie: „  Anna Testowa  ” po obcięciu spacji to „Anna Testowa”. Config nie jest czytany, bo dekret ma osobę.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
        osoba_odpowiedzialna="  Anna Testowa  ",
    )
    assert _dekret(wiersze).d_9 == "Anna Testowa"


def test_d_9_bez_osoby_w_dekrecie_bierze_obcieta_wartosc_z_configu():
    for pusta in (None, "", "   "):
        wiersze = _wiersze_dekretu(
            {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
            osoba_odpowiedzialna=pusta,
        )
        assert _dekret(wiersze, osoba_domyslna=lambda: "  Jan Testowy ").d_9 == "Jan Testowy"


def test_d_9_limit_256_znakow_po_obcieciu_spacji_dla_obu_zrodel():
    # Ręcznie: 256 liter to dokładnie limit; 256 liter z dwiema spacjami z każdej strony po obcięciu też mieści się.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
        osoba_odpowiedzialna="  " + "A" * 256 + "  ",
    )
    assert _dekret(wiersze).d_9 == "A" * 256

    za_dluga = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
        osoba_odpowiedzialna="A" * 257,
    )
    with pytest.raises(KsiegiError) as blad:
        _dekret(za_dluga)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_osoba_za_dluga"

    bez_osoby = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
        osoba_odpowiedzialna=None,
    )
    with pytest.raises(KsiegiError) as blad:
        _dekret(bez_osoby, osoba_domyslna=lambda: "B" * 257)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_osoba_za_dluga"


def _zaplata_z_wyciagu(**pozycja: object) -> list[sqlite3.Row]:
    """Zapłata 123,00 zł = 12300 gr: Wn 130 (bank) i Ma 200 (rozrachunek). Z zapisem Ma wiąże się
    pozycja wyciągu nr 7 z numerem referencyjnym REF-0042 i datą waluty 13.03.2026, a operacja jest 12.03.2026."""
    return _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300},
        {
            "lp": 2, "konto_numer": "200", "strona": "Ma", "kwota_grosze": 12300,
            "wyciag_id": 7, "wyciagi_n": 1, "wyciag_nr_ref": "REF-0042", "wyciag_data": "2026-03-13",
            **pozycja,
        },
    )


def test_zaplata_z_wyciagu_ma_numer_referencyjny_banku_a_nie_dw():
    # C030#2: dowód zapłaty z wyciągu to wyciąg, nie „DW-17”. D_7 idzie z daty waluty pozycji (13.03).
    dekret = _dekret(_zaplata_z_wyciagu())
    assert (dekret.d_4, dekret.d_5, dekret.d_7) == ("REF-0042", "Wyciąg bankowy", date(2026, 3, 13))
    assert dekret.d_6 == date(2026, 3, 12)
    assert dekret.d_11_grosze == 12300


def test_zaplata_z_wyciagu_bez_numeru_referencyjnego_odmawia():
    with pytest.raises(KsiegiError) as blad:
        _dekret(_zaplata_z_wyciagu(wyciag_nr_ref=None))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_numeru_wyciagu"


def test_zaplata_z_wyciagu_z_zaslepka_nonref_odmawia_jak_bez_numeru():
    # Ręcznie: pozycja `:61:...NTRFNONREF//0001` nie ma referencji banku, więc "NONREF" nie może być D_4.
    with pytest.raises(KsiegiError) as blad:
        _dekret(_zaplata_z_wyciagu(wyciag_nr_ref="NONREF"))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_numeru_wyciagu"


def test_zaplata_z_wyciagu_nonref_z_numerem_dowodu_idzie_numerem_dekretu():
    # NONREF nie jest ścianą: numer dowodu wpisany na dekrecie jest D_4. Ręcznie: WB 9/2026 z 9.03.2026,
    # zewnętrzny obcy; D_7 to data dowodu 9.03.2026, a nie data waluty pozycji 13.03.2026.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300,
         "typ_dowodu": "zewnetrzny_obcy", "numer_dowodu": "WB 9/2026", "data_dowodu": "2026-03-09"},
        {"lp": 2, "konto_numer": "200", "strona": "Ma", "kwota_grosze": 12300,
         "wyciag_id": 7, "wyciagi_n": 1, "wyciag_nr_ref": "NONREF", "wyciag_data": "2026-03-13",
         "typ_dowodu": "zewnetrzny_obcy", "numer_dowodu": "WB 9/2026", "data_dowodu": "2026-03-09"},
    )
    dekret = _dekret(wiersze)
    assert (dekret.d_4, dekret.d_5, dekret.d_7) == ("WB 9/2026", "Dowód zewnętrzny obcy", date(2026, 3, 9))


def test_zaplata_z_wyciagu_z_numerem_dowodu_ma_pierwszenstwo_przed_referencja_banku():
    # Księga pokazuje „WB 9/2026”, więc JPK ma ten sam numer, a nie referencję REF-0042 z wyciągu.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300,
         "typ_dowodu": "zewnetrzny_obcy", "numer_dowodu": "WB 9/2026", "data_dowodu": "2026-03-09"},
        {"lp": 2, "konto_numer": "200", "strona": "Ma", "kwota_grosze": 12300,
         "wyciag_id": 7, "wyciagi_n": 1, "wyciag_nr_ref": "REF-0042", "wyciag_data": "2026-03-13",
         "typ_dowodu": "zewnetrzny_obcy", "numer_dowodu": "WB 9/2026", "data_dowodu": "2026-03-09"},
    )
    dekret = _dekret(wiersze)
    assert dekret.d_4 == "WB 9/2026"


def test_zaplata_z_wyciagu_nonref_bez_numeru_dowodu_wskazuje_uzupelnienie():
    with pytest.raises(KsiegiError) as blad:
        _dekret(_zaplata_z_wyciagu(wyciag_nr_ref="NONREF"))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_numeru_wyciagu"
    assert "ksiegi dekret uzupelnij-dowod --dekret 1 --numer-dowodu" in str(blad.value)


def test_zaplata_wiazaca_wiele_pozycji_wyciagu_odmawia():
    with pytest.raises(KsiegiError) as blad:
        _dekret(_zaplata_z_wyciagu(wyciagi_n=2))
    assert blad.value.kod == "ksiegi.jpk_kr_pd_wyciagow_wiele"


def test_dekret_z_zewnetrznym_typem_dowodu_bez_numeru_odmawia_zamiast_dw():
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300, "typ_dowodu": "zewnetrzny_obcy"},
        {"lp": 2, "konto_numer": "700", "strona": "Ma", "kwota_grosze": 12300, "typ_dowodu": "zewnetrzny_obcy"},
    )
    with pytest.raises(KsiegiError) as blad:
        _dekret(wiersze)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_dowod_bez_numeru"


def test_dekret_z_numerem_dowodu_niesie_numer_typ_i_date_dowodu():
    # Ręcznie: FV/77 z 8.03.2026 to zewnętrzny obcy dowód, więc D_4 = FV/77, D_5 = "Dowód zewnętrzny obcy",
    # D_7 = 8.03.2026 (data dowodu, a nie data operacji 12.03.2026). Bez poprawki to odmowa dla całego roku.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300, "typ_dowodu": "zewnetrzny_obcy",
         "numer_dowodu": "FV/77", "data_dowodu": "2026-03-08"},
        {"lp": 2, "konto_numer": "700", "strona": "Ma", "kwota_grosze": 12300, "typ_dowodu": "zewnetrzny_obcy",
         "numer_dowodu": "FV/77", "data_dowodu": "2026-03-08"},
    )
    dekret = _dekret(wiersze)
    assert (dekret.d_4, dekret.d_5, dekret.d_7) == ("FV/77", "Dowód zewnętrzny obcy", date(2026, 3, 8))


def test_dekret_z_numerem_dowodu_bez_typu_odmawia_zamiast_wypelniacza():
    # Numer FV/77 bez typu: D_5 bez typu byłby wypełniaczem (reguła 5), więc dekret odmawia.
    # Bez poprawki ten dekret dostawał „Dowód wewnętrzny” i plik przechodził.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "130", "strona": "Wn", "kwota_grosze": 12300, "numer_dowodu": "FV/77"},
        {"lp": 2, "konto_numer": "700", "strona": "Ma", "kwota_grosze": 12300, "numer_dowodu": "FV/77"},
    )
    with pytest.raises(KsiegiError) as blad:
        _dekret(wiersze)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_dowod_bez_typu"


def test_dekret_bez_dokumentu_i_bez_wyciagu_zostaje_dowodem_wewnetrznym():
    # Amortyzacja, zamknięcie i różnica kursowa nie mają dokumentu ani pozycji wyciągu: DW jak dotad.
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "400", "strona": "Wn", "kwota_grosze": 12300},
        {"lp": 2, "konto_numer": "100", "strona": "Ma", "kwota_grosze": 12300},
    )
    dekret = _dekret(wiersze)
    assert (dekret.d_4, dekret.d_5, dekret.d_7) == ("DW-17", "Dowód wewnętrzny", date(2026, 3, 12))


_DOKUMENT_SPRZEDAZY: dict[str, object] = {
    "dokument_id": 1, "dok_rodzaj": "faktura_sprzedazy", "numer_dokumentu": "FV/2026/1",
    "data_dokumentu": "2026-03-10", "zrodlo": "import",
}


def _dekret_z_dokumentem(**pola: object) -> kr_pd.DekretKr:
    """Sprzedaż 1000,00 zł = 100000 gr (Wn 100 / Ma 700) z dokumentem faktury. `pola` nadpisują kontrahenta."""
    wiersze = _wiersze_dekretu(
        {"lp": 1, "konto_numer": "100", "strona": "Wn", "kwota_grosze": 100000},
        {"lp": 2, "konto_numer": "700", "strona": "Ma", "kwota_grosze": 100000},
        **{**_DOKUMENT_SPRZEDAZY, **pola},
    )
    return _dekret(wiersze)


def test_nabywca_z_vat_ue_niesie_kraj_i_numer_bez_prefiksu_a_nie_polski_nip():
    # C030#3: numer VAT UE 2020317068 (10 cyfr, pasuje do TNrNIP) z Słowacji idzie z T_2=SK i T_3=2020317068,
    # a T_1 i D_3 to SK2020317068. Polski NIP z T_2=PL byłby fałszywym kontrahentem.
    dekret = _dekret_z_dokumentem(kontrahent_nip="2020317068", fs_rodzaj_id="vat_ue", fs_kod_kraju="SK")
    assert dekret.kontrahent == kr_pd.KontrahentKr("SK", "2020317068")
    assert dekret.kontrahent.kod == "SK2020317068"


def test_nabywca_z_niemiecka_9_cyfrowa_vat_ue_nie_blokuje_dekretu():
    # C030#3: niemiecki numer VAT UE ma 9 cyfr, więc nie przechodził wzorca polskiego NIP-u i odmawiał na stałe.
    dekret = _dekret_z_dokumentem(kontrahent_nip="123456789", fs_rodzaj_id="vat_ue", fs_kod_kraju="DE")
    assert dekret.kontrahent == kr_pd.KontrahentKr("DE", "123456789")


def test_nabywca_z_innym_identyfikatorem_idzie_z_kodem_kraju_z_faktury():
    dekret = _dekret_z_dokumentem(kontrahent_nip="9876543210ABC", fs_rodzaj_id="nr_id", fs_kod_kraju="UA")
    assert dekret.kontrahent == kr_pd.KontrahentKr("UA", "9876543210ABC")
    assert dekret.kontrahent.kod == "UA9876543210ABC"


def test_polski_nip_bez_faktury_sprzedazy_zostaje_z_kodem_pl():
    dekret = _dekret_z_dokumentem(kontrahent_nip="1111111111", fs_rodzaj_id="nip", fs_kod_kraju="PL")
    assert dekret.kontrahent == kr_pd.KontrahentKr("PL", "1111111111")
    assert dekret.kontrahent.kod == "1111111111"


def test_numer_kontrahenta_dluzszy_niz_50_znakow_odmawia():
    with pytest.raises(KsiegiError) as blad:
        _dekret_z_dokumentem(kontrahent_nip="1" * 51, fs_rodzaj_id="nr_id", fs_kod_kraju="UA")
    assert blad.value.kod == "ksiegi.jpk_kr_pd_nr_kontrahenta_zly"


def test_zagraniczny_kontrahent_przechodzi_xsd_z_krajem_w_t2():
    kontrahent = kr_pd.KontrahentKr("SK", "2020317068")
    dane = replace(_dane(), dzienniki=(replace(_dane().dzienniki[0], kontrahent=kontrahent),), kontrahenci=(kontrahent,))
    xml = _xml(dane)
    wynik = WALIDATOR.waliduj(xml)
    assert wynik.ok, wynik.bledy
    kontrahent_xml = next(el for el in etree.fromstring(xml).iter() if etree.QName(el).localname == "Kontrahent")
    assert {etree.QName(c).localname: c.text for c in kontrahent_xml} == {
        "T_1": "SK2020317068", "T_2": "SK", "T_3": "2020317068",
    }


def test_numer_vat_ue_z_prefiksem_bez_faktury_sprzedazy_rozbija_kraj_i_numer():
    # Dokument z kartoteki, kontrahent IE6388047V bez faktury sprzedaży: prefiks IE to kraj, reszta to numer.
    dekret = _dekret_z_dokumentem(kontrahent_nip="IE6388047V", fs_rodzaj_id=None, fs_kod_kraju=None)
    assert dekret.kontrahent == kr_pd.KontrahentKr("IE", "6388047V")
    assert dekret.kontrahent.kod == "IE6388047V"


def test_numer_vat_ue_z_przedrostkiem_el_daje_kraj_gr():
    # EL to przedrostek numeru VAT UE Grecji, w JPK kod kraju to GR.
    dekret = _dekret_z_dokumentem(kontrahent_nip="EL123456789", fs_rodzaj_id=None, fs_kod_kraju=None)
    assert dekret.kontrahent == kr_pd.KontrahentKr("GR", "123456789")


def test_numer_bez_przedrostka_kraju_ue_dalej_odmawia():
    # Ręcznie: 0123456789 nie ma przedrostka i nie pasuje do NIP, więc program nie zgaduje kraju.
    with pytest.raises(KsiegiError) as blad:
        _dekret_z_dokumentem(kontrahent_nip="0123456789", fs_rodzaj_id=None, fs_kod_kraju=None)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_nip_kontrahenta_zly"


def test_dostawca_z_faktury_poza_ksef_niesie_kraj_i_numer_oczyszczony():
    # Faktura zakupu spoza KSeF od dostawcy z US: T_2=US, T_3 to numer bez spacji i myślników (jak w klasyfikuj_dostawce).
    # Ręcznie: "12-345 678" po oczyszczeniu to "12345678".
    dekret = _dekret_z_dokumentem(
        dok_rodzaj="faktura_zakupu", kontrahent_nip="12345678", fz_zrodlo="poza_ksef", fz_kraj="US",
        fz_nr_vat="12-345 678",
    )
    assert dekret.kontrahent == kr_pd.KontrahentKr("US", "12345678")


def test_dostawca_poza_ksef_z_wpisem_brak_nie_ma_kontrahenta():
    # Wpis BRAK to decyzja człowieka: brak numeru usługodawcy z UE, więc dekret idzie bez kontrahenta, a nie z odmową.
    dekret = _dekret_z_dokumentem(
        dok_rodzaj="faktura_zakupu", kontrahent_nip="BRAK", fz_zrodlo="poza_ksef", fz_kraj="IE", fz_nr_vat="BRAK",
    )
    assert dekret.kontrahent is None


def test_zakup_z_ue_z_prefiksem_przechodzi_xsd_z_krajem_w_t2():
    kontrahent = kr_pd.KontrahentKr("IE", "6388047V")
    dane = replace(_dane(), dzienniki=(replace(_dane().dzienniki[0], kontrahent=kontrahent),), kontrahenci=(kontrahent,))
    xml = _xml(dane)
    wynik = WALIDATOR.waliduj(xml)
    assert wynik.ok, wynik.bledy
    kontrahent_xml = next(el for el in etree.fromstring(xml).iter() if etree.QName(el).localname == "Kontrahent")
    assert {etree.QName(c).localname: c.text for c in kontrahent_xml} == {
        "T_1": "IE6388047V", "T_2": "IE", "T_3": "6388047V",
    }


_NUMER_KSEF = "2222222222-20260310-ABCDEF-123456-AB"


def _wpis_sprzed_0336(conn, okres_id: int, rodzaj: str, kwota: str, **pola: object) -> int:
    """Wpis zapisany jak przed migracją 0336: bez odpowiedzi i ze znacznikiem z migracji 0484. Zamknięty okres
    nie przyjmuje takiej zmiany, więc stan tworzy się w otwartym okresie, zanim się go zamknie."""
    wpis = podatki_cit.zapisz_roznice(
        conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj=rodzaj, kwota=Decimal(kwota),
        opis=f"Wpis sprzed 0336: {rodzaj}", podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
        **pola,
    )
    conn.execute(
        "UPDATE roznica_podatkowa SET charakter = NULL, rok_ujecia_w_ksiegach = NULL, wymaga_odpowiedzi = 1 "
        "WHERE id = ?",
        (wpis,),
    )
    return wpis


def test_wpis_bez_odpowiedzi_zatrzymuje_plik_i_nic_nie_zapisuje(spolka_jpk):
    """Wpis sprzed 0336 bez charakteru zatrzymuje JPK_KR_PD: nic nie idzie do dziennika i nie powstaje plik. Bez
    poprawki 500,00 zł trafiłoby do K_2 z ostrzeżeniem, czyli do pola, którego program nie zna."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    wpis = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_roznica_bez_odpowiedzi"
    assert f"nr {wpis}: przychód niepodatkowy bez charakteru" in str(blad.value)
    assert f"cit roznica uzupelnij --id {wpis} --charakter trwaly" in str(blad.value)
    # Komunikat podaje też drogę przez okno i stronę, bo użytkownik zwykle tam klika, a nie w terminalu.
    assert "„Uzupełnij odpowiedź…”" in str(blad.value)
    assert "„Zapisz odpowiedź”" in str(blad.value)
    # Nowa droga jest pełna: zakładka w oknie, wybór okresu na stronie, potem sekcja z odpowiedzią.
    assert "„Różnice”" in str(blad.value)
    assert "„Zestawienie roczne (dane do CIT-8)”" in str(blad.value)
    assert "„Pobierz zestawienie roczne”" in str(blad.value)
    assert "„Odpowiedź na wpis sprzed rozróżnienia”" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_odpowiedz_w_zamknietym_okresie_daje_k_1_i_k_6_i_wpis_w_dzienniku(spolka_jpk):
    """Odpowiedź dopisana po zamknięciu okresu: przychód trwale zwolniony idzie do K_1, koszt z rokiem 2025 do K_6.
    Kwoty ręcznie: 500,00 zł = 50000 gr w K_1; 123,00 zł = 12300 gr w K_6. K_2 i K_8 zostają zerem."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    przychod = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00", rok_ujecia_w_ksiegach=2025)
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=przychod, charakter="trwaly")
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, rok_ujecia_w_ksiegach=2025)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id, niezerowe=("K_1", "K_6"))

    wynik = uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA)

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    rpd = _rpd_z_xml(wynik.xml_bytes)
    assert rpd["K_1"] == "500.00" and rpd["K_6"] == "123.00"
    assert rpd["K_2"] == "0.00" and rpd["K_8"] == "0.00"
    assert _liczba_dziennika(conn, "uzupelnienie_roznicy_podatkowej") == 2


def test_zamkniety_okres_nie_przyjmuje_zmiany_kwoty_przy_uzupelnieniu(spolka_jpk):
    """Po złożeniu CIT-8 za rok okresu wyzwalacz z migracji 0507 odmawia zmiany kwoty, także razem z uzupełnieniem.
    Ręcznie: przychód 500,00 zł (50000 gr) z charakterem przejściowym, CIT-8 złożony za 2026.
    Oczekiwane: `IntegrityError` przy zmianie kwoty na 999,00 zł (99900 gr) i przy zmianie kwoty razem z charakterem.
    Wiersz zostaje z kwotą 50000 gr i charakterem `przejsciowy` (taki zapisano na początku).
    Na kodzie, w którym wyzwalacz nie chroni zamkniętego okresu po CIT-8, ta zmiana przechodzi i test pada."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    wpis = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    # Odpowiedź na pytanie o charakter przechodzi w zamkniętym okresie także po CIT-8 (migracja 0507: „wolno dopisać
    # charakter”), więc uzupełnienie idzie przed złożeniem CIT-8, a zmiana kwoty już po nim.
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=wpis, charakter="przejsciowy")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE roznica_podatkowa SET kwota_grosze = 99900 WHERE id = ?", (wpis,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE roznica_podatkowa SET charakter = 'trwaly', kwota_grosze = 99900 WHERE id = ?", (wpis,))
    assert tuple(conn.execute("SELECT kwota_grosze, charakter FROM roznica_podatkowa WHERE id = ?", (wpis,)).fetchone()) == (
        50000,
        "przejsciowy",
    )


def test_druga_odpowiedz_nie_podmienia_pierwszej(spolka_jpk):
    """Druga odpowiedź na pytanie o charakter odmawia zdaniem. Po złożeniu CIT-8 wyzwalacz 0507 dodatkowo blokuje
    bezpośredni UPDATE zmiany charakteru z „trwały” na „przejściowy”.
    Ręcznie: przychód z charakterem `przejsciowy`, odpowiedź „trwaly”, CIT-8 za 2026, potem próby podmiany.
    Oczekiwane: dwie odmowy `podatki.roznica_odpowiedziana`, a UPDATE charakteru daje `IntegrityError`."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    wpis = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=wpis, charakter="trwaly")
    for charakter in ("przejsciowy", "trwaly"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=wpis, charakter=charakter)
        assert blad.value.kod == "podatki.roznica_odpowiedziana"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE roznica_podatkowa SET charakter = 'przejsciowy' WHERE id = ?", (wpis,))
    assert conn.execute("SELECT charakter FROM roznica_podatkowa WHERE id = ?", (wpis,)).fetchone()[0] == "trwaly"
    assert _liczba_dziennika(conn, "uzupelnienie_roznicy_podatkowej") == 1


def test_zamkniety_okres_bez_cit8_przepuszcza_zmiane_kwoty(spolka_jpk):
    """Strażnik granicy z migracji 0507: w zamkniętym okresie, za który CIT-8 nie jest złożony, ewidencja różnic
    nadal się zmienia, bo wiersz wchodzi do zeznania dopiero po CIT-8.
    Ręcznie: przychód 500,00 zł, okres zamknięty, bez wpisu CIT-8; zmiana kwoty na 999,00 zł (99900 gr).
    Oczekiwane: UPDATE przechodzi, kwota w bazie 99900 gr.
    Na kodzie, w którym wyzwalacz blokuje samo zamknięcie okresu, ta zmiana odmawia i test pada."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    wpis = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    conn.execute("UPDATE roznica_podatkowa SET kwota_grosze = 99900 WHERE id = ?", (wpis,))
    assert conn.execute("SELECT kwota_grosze FROM roznica_podatkowa WHERE id = ?", (wpis,)).fetchone()[0] == 99900


def test_druga_odpowiedz_nazywa_tylko_pole_ktore_jest_wypelnione(spolka_jpk):
    """Odmowa drugiej odpowiedzi podaje to pole, które już stoi w wierszu: charakter przychodu albo rok kosztu.
    Puste pole nie pojawia się jako „None”, bo czytałoby się to jak zapisaną wartość."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    przychod = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=przychod, charakter="trwaly")
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, rok_ujecia_w_ksiegach=2025)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=przychod, charakter="przejsciowy")
    assert blad.value.kod == "podatki.roznica_odpowiedziana"
    assert "(charakter „trwaly”)" in str(blad.value)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, rok_ujecia_w_ksiegach=2026)
    assert blad.value.kod == "podatki.roznica_odpowiedziana"
    assert "(rok 2025)" in str(blad.value)
    assert "None" not in str(blad.value)


def test_odpowiedz_pyta_o_pole_rodzaju_i_tylko_o_wpis_z_brakiem(spolka_jpk):
    """Przychód przyjmuje charakter, koszt rok; odpowiedź nie wchodzi w drugie pole. Wpis, który ma odpowiedź
    od początku (zapisany po 0336), nie czeka na pytanie i nie da się go uzupełnić."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    przychod = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00", rok_ujecia_w_ksiegach=2025)
    nowy = podatki_cit.zapisz_roznice(
        conn, okres_id=okres_id, data_ujecia=date(_ROK, 6, 30), rodzaj="przychod_niepodatkowy",
        kwota=Decimal("10.00"), opis="Nowy wpis", podstawa_prawna="art. 16 ust. 1 ustawy o CIT (dane testowe)",
        charakter="przejsciowy",
    )
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    with pytest.raises(NieprawidloweDaneError, match="trzeba oznaczyć"):
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=przychod, rok_ujecia_w_ksiegach=2025)
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko przychodu"):
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, charakter="trwaly")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=nowy, charakter="trwaly")
    assert blad.value.kod == "podatki.roznica_bez_pytania"


def test_koszt_nieujety_w_zamknietym_okresie_daje_k_8_i_jeden_wpis_w_dzienniku(spolka_jpk):
    """Koszt 123,00 zł bez roku, odpowiedź „nieujęty w księgach” po zamknięciu: plik powstaje, K_8 = 123,00 zł,
    K_6 = 0,00 zł i jeden wpis w dzienniku odpowiedzi."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, nieujety_w_ksiegach=True)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id, niezerowe=("K_8",))

    wynik = uslugi_jpk_kr_pd.generuj(cfg, conn, okres_id, kontekst=kontekst, data_wytworzenia=DATA_WYTWORZENIA)

    assert WALIDATOR.waliduj(wynik.xml_bytes).ok
    rpd = _rpd_z_xml(wynik.xml_bytes)
    assert rpd["K_8"] == "123.00" and rpd["K_6"] == "0.00"
    assert _liczba_dziennika(conn, "uzupelnienie_roznicy_podatkowej") == 1


def test_druga_odpowiedz_po_nieujetym_odmawia_i_niczego_nie_zmienia(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, nieujety_w_ksiegach=True)
    for pytanie in ({"rok_ujecia_w_ksiegach": 2025}, {"nieujety_w_ksiegach": True}):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, **pytanie)
        assert blad.value.kod == "podatki.roznica_bez_pytania"
    stan = "SELECT wymaga_odpowiedzi, charakter, rok_ujecia_w_ksiegach FROM roznica_podatkowa WHERE id = ?"
    assert tuple(conn.execute(stan, (koszt,)).fetchone()) == (0, None, None)
    assert _liczba_dziennika(conn, "uzupelnienie_roznicy_podatkowej") == 1


def test_nieujety_przychod_odmawia_bez_zmiany(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    przychod = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko kosztu") as blad:
        uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=przychod, nieujety_w_ksiegach=True)
    assert blad.value.kod == "podatki.roznica_uzupelnij"
    stan = "SELECT wymaga_odpowiedzi, charakter FROM roznica_podatkowa WHERE id = ?"
    assert tuple(conn.execute(stan, (przychod,)).fetchone()) == (1, None)
    assert _liczba_dziennika(conn, "uzupelnienie_roznicy_podatkowej") == 0


def test_odpowiedz_musi_byc_dokladnie_jedna(spolka_jpk):
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00")
    for pytanie in (
        {},
        {"rok_ujecia_w_ksiegach": 2025, "nieujety_w_ksiegach": True},
        {"charakter": "trwaly", "nieujety_w_ksiegach": True},
    ):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, **pytanie)
        assert blad.value.kod == "podatki.roznica_uzupelnij"
    assert tuple(conn.execute("SELECT wymaga_odpowiedzi FROM roznica_podatkowa WHERE id = ?", (koszt,)).fetchone()) == (1,)


def test_zamkniety_okres_po_nieujetym_nie_przepuszcza_zmian_znacznika_kwoty_ani_roku(spolka_jpk):
    """Wyzwalacz 0484 w zamkniętym okresie: znacznik 1 na 0 tylko jako odpowiedź „nieujęty”, powrót 0 na 1 nie.
    Po odpowiedzi wiersz zostaje bez zmian, a zmiana kwoty, znacznika, roku albo przychodu odmawia.
    Po złożeniu CIT-8 za rok okresu (migracja 0507) odmowa obowiązuje także dla odpowiedzi, co testujemy tu."""
    cfg, conn, okres_id = spolka_jpk
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    _dodaj_dekrety_testowe(conn, kontekst)
    koszt = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "123.00")
    drugi = _wpis_sprzed_0336(conn, okres_id, "koszt_podatkowy_spoza_ksiag", "77.00")
    przychod = _wpis_sprzed_0336(conn, okres_id, "przychod_niepodatkowy", "500.00", charakter="przejsciowy")
    ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_id)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    stan = "SELECT kwota_grosze, wymaga_odpowiedzi, charakter, rok_ujecia_w_ksiegach FROM roznica_podatkowa WHERE id = ?"
    uslugi_cit.uzupelnij_roznice(conn, kontekst=kontekst, roznica_id=koszt, nieujety_w_ksiegach=True)
    przed = {w: tuple(conn.execute(stan, (w,)).fetchone()) for w in (koszt, drugi, przychod)}
    assert przed[koszt] == (12300, 0, None, None)

    proby = (
        ("UPDATE roznica_podatkowa SET wymaga_odpowiedzi = 1 WHERE id = ?", (koszt,)),
        ("UPDATE roznica_podatkowa SET rok_ujecia_w_ksiegach = 2025 WHERE id = ?", (koszt,)),
        ("UPDATE roznica_podatkowa SET kwota_grosze = 99900 WHERE id = ?", (koszt,)),
        ("UPDATE roznica_podatkowa SET wymaga_odpowiedzi = 0, kwota_grosze = 99900 WHERE id = ?", (drugi,)),
        ("UPDATE roznica_podatkowa SET wymaga_odpowiedzi = 0 WHERE id = ?", (przychod,)),
    )
    for zapytanie, parametry in proby:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(zapytanie, parametry)
    assert {w: tuple(conn.execute(stan, (w,)).fetchone()) for w in (koszt, drugi, przychod)} == przed


def _faktura_wystawiona(**pola: object) -> kr_pd.DekretKr:
    """Sprzedaż z dokumentem `wystawienie` i wierszem faktury; `pola` nadpisują status, tryb i numer KSeF."""
    return _dekret_z_dokumentem(
        zrodlo="wystawienie", kontrahent_nip="2222222222", fs_rodzaj_id="nip", fs_kod_kraju="PL", **pola,
    )


def test_faktura_odrzucona_przez_ksef_nie_ma_d_12_i_nie_odmawia():
    # C030#4: faktura odrzucona nie dostała numeru i nigdy go nie dostanie, więc D_12 pomijamy.
    # Sprzedaż 1000,00 zł = 100000 gr, ta sama wartość w D_11.
    dekret = _faktura_wystawiona(fs_status="odrzucona", nr_ksef=None)
    assert dekret.d_12_ksef is None
    assert dekret.d_11_grosze == 100000


def test_nadpisanie_zlozenia_po_korekcie_odmawia_i_nie_rusza_plikow(spolka_jpk):
    """Plik złożenia pierwotnego jest dowodem tego, co poszło do urzędu. Po korekcie `nadpisz` go nie nadpisuje:
    odmowa `ksiegi.jpk_kr_pd_jest_korekta`, a bajty złożenia i korekty zostają bez zmian. Przed poprawką `nadpisz`
    przepisywał złożenie pierwotne."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    bajty_zlozenia = pierwszy.sciezka_xml.read_bytes()
    korekta = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
    )
    bajty_korekty = korekta.sciezka_xml.read_bytes()

    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=datetime(2026, 3, 1, 9, 0, 0, tzinfo=UTC), nadpisz=True,
        )

    assert blad.value.kod == "ksiegi.jpk_kr_pd_jest_korekta"
    assert pierwszy.sciezka_xml.read_bytes() == bajty_zlozenia
    assert korekta.sciezka_xml.read_bytes() == bajty_korekty


def test_korekta_po_usunieciu_pliku_zlozenia_powstaje_z_celem_2(spolka_jpk):
    """Baza przywrócona bez katalogu z plikami: dziennik zna złożenie, pliku nie ma. Korekta ma powstać z
    CelZlozenia 2, a nie odmawiać `ksiegi.jpk_kr_pd_korekta_bez_pliku`. Przed poprawką odmawiała."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    pierwszy.sciezka_xml.unlink()

    korekta = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
    )

    assert korekta.sciezka_xml.name.endswith("_korekta.xml")
    assert korekta.sciezka_xml.exists()
    assert etree.fromstring(korekta.xml_bytes).xpath("//*[local-name()='CelZlozenia']/text()") == ["2"]


def test_korekta_bez_pierwszego_pliku_odmawia_i_nie_zapisuje_dziennika(spolka_jpk):
    """C030#7: CelZlozenia 2 wymaga zapisanego pliku za okres. Bez niego program odmawia, a nie
    wypuszcza korektę bez złożenia pierwszego. Bez poprawki generowanie przechodzi, więc test jest czerwony."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
        )

    assert blad.value.kod == "ksiegi.jpk_kr_pd_korekta_bez_pliku"
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_korekta_po_zapisanym_pliku_niesie_cel_zlozenia_2(spolka_jpk):
    """C030#7: po zapisanym pierwszym pliku korekta z `nadpisz` daje CelZlozenia 2 w pliku, a pierwszy plik
    ma 1. Znacznik sprawdzam w XML wynikowym, nie w parametrze."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    korekta = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA, nadpisz=True, korekta=True,
    )

    cel = "//*[local-name()='CelZlozenia']/text()"
    assert etree.fromstring(pierwszy.xml_bytes).xpath(cel) == ["1"]
    assert etree.fromstring(korekta.xml_bytes).xpath(cel) == ["2"]


def test_korekta_zapisuje_obok_zlozenia_bez_nadpisz_i_pobranie_wskazuje_najnowsza(spolka_jpk):
    """Plik złożenia pierwotnego jest dowodem tego, co poszło do urzędu. Korekta idzie do osobnego pliku bez
    `nadpisz`, kolejna dostaje `_korekta2`, a pobranie i podgląd wskazują ostatni plik. Plik złożenia zostaje bajt w bajt."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    bajty_zlozenia = pierwszy.sciezka_xml.read_bytes()
    korekta = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
    )
    korekta2 = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
    )

    assert korekta.sciezka_xml.name.endswith("_korekta.xml")
    assert korekta2.sciezka_xml.name.endswith("_korekta2.xml")
    assert korekta.nadpisano is False
    assert pierwszy.sciezka_xml.read_bytes() == bajty_zlozenia
    assert korekta.sciezka_xml.exists() and korekta2.sciezka_xml.exists()
    assert uslugi_jpk_kr_pd.sciezka_zapisanego(cfg, conn, okres_id) == korekta2.sciezka_xml


def _odmowa_zapisu_pliku(monkeypatch) -> None:
    """Atrapa `os.replace` w zapisie pliku: wpis w dzienniku zostaje, bajty czekają w `plik_oczekujacy`."""

    def padnij(zrodlo, cel):
        raise OSError("przerwano")

    monkeypatch.setattr(core_pliki.os, "replace", padnij)


def test_nieudane_nadpisanie_zostawia_plik_w_kolejce_i_pobranie_odmawia(spolka_jpk, monkeypatch):
    """Złożenie zapisane, nadpisanie pada na zapisie pliku. Wpis i nowa treść czekają w `plik_oczekujacy`, a pobranie
    odmawia kodem `jpk.plik_zalegly_zapis`, zamiast oddać stary plik. Przed poprawką kolejka była pusta,
    a `sciezka_zapisanego` zwracał stary plik."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    _odmowa_zapisu_pliku(monkeypatch)

    with pytest.raises(PlikWynikuError):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=datetime(2026, 3, 1, 9, 0, 0, tzinfo=UTC), nadpisz=True,
        )

    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0] == 1
    with pytest.raises(KsiegiError) as odmowa:
        uslugi_jpk_kr_pd.sciezka_zapisanego(cfg, conn, okres_id)
    assert odmowa.value.kod == "jpk.plik_zalegly_zapis"
    assert "plik ponow" in str(odmowa.value)


def test_korekta_z_zaleglym_zapisem_nie_daje_pobrania_zlozenia(spolka_jpk, monkeypatch):
    """Złożenie zapisane, korekta pada na zapisie pliku. Korekta czeka w `plik_oczekujacy`, więc pobranie odmawia,
    zamiast oddać złożenie. Przed poprawką korekta nie była w kolejce, a `sciezka_zapisanego` zwracał złożenie."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    _odmowa_zapisu_pliku(monkeypatch)

    with pytest.raises(PlikWynikuError):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
        )

    with pytest.raises(KsiegiError) as odmowa:
        uslugi_jpk_kr_pd.sciezka_zapisanego(cfg, conn, okres_id)
    assert odmowa.value.kod == "jpk.plik_zalegly_zapis"


def test_korekta_przy_zaleglym_zlozeniu_odmawia_i_nie_dopisuje_wpisu(spolka_jpk, monkeypatch):
    """Złożenie zapisało się w dzienniku, ale plik nie trafił na dysk. Korekta do takiego złożenia nie może powstać:
    urząd nie dostał złożenia, na które korekta by się powoływała. Odmowa `jpk.plik_zalegly_zapis` przychodzi przed
    zapisem, więc wpis `jpk.kr_pd.korekta` nie powstaje. Warunek chroni tań odmowa, nie kolejka: bez niego korekta
    zapisałaby się przed złożeniem na dysku."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    _odmowa_zapisu_pliku(monkeypatch)
    with pytest.raises(PlikWynikuError):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA,
        )
    monkeypatch.undo()
    przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'jpk.kr_pd.korekta'").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
        )

    assert blad.value.kod == "jpk.plik_zalegly_zapis"
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'jpk.kr_pd.korekta'").fetchone()[0] == przed
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0] == 1


def test_dwie_korekty_w_jednej_transakcji_dostaja_rozne_nazwy(spolka_jpk):
    """Pierwsza korekta czeka w `plik_oczekujacy`, a jej plik jeszcze nie powstał na dysku. Druga korekta w tej samej
    transakcji musi zająć `_korekta2`. Przed poprawką obie dostawały `_korekta`, więc druga nadpisałaby pierwszą."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )

    with transakcja(conn):
        korekta = uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
        )
        korekta2 = uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, korekta=True,
        )

    assert korekta.sciezka_xml.name.endswith("_korekta.xml")
    assert korekta2.sciezka_xml.name.endswith("_korekta2.xml")
    assert korekta.sciezka_xml.exists() and korekta2.sciezka_xml.exists()


def test_ponowione_zapisanie_daje_plik_o_sha256_z_wpisu(spolka_jpk, monkeypatch):
    """Nieudany zapis nadpisania czeka w kolejce. Ponowienie zapisuje nowe bajty, których skrót zgadza się z wpisem
    w dzienniku (`plik_wynikowy`), a nie stare bajty złożenia."""
    cfg, conn, okres_id = spolka_jpk
    _dodaj_dekrety_testowe(conn, kontekst_testowy(_KONTEKST_TESTU))
    ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy(_KONTEKST_TESTU), okres_id=okres_id)
    _potwierdz_wszystkie_zera(cfg, conn, okres_id)
    pierwszy = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
        data_wytworzenia=DATA_WYTWORZENIA,
    )
    bajty_zlozenia = pierwszy.sciezka_xml.read_bytes()
    _odmowa_zapisu_pliku(monkeypatch)
    with pytest.raises(PlikWynikuError):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=datetime(2026, 3, 1, 9, 0, 0, tzinfo=UTC), nadpisz=True,
        )
    monkeypatch.undo()

    zapisane, bledy = core_plik_wyniku.ponow_oczekujace(conn)

    assert bledy == []
    assert pierwszy.sciezka_xml in zapisane
    bajty_po_ponowieniu = pierwszy.sciezka_xml.read_bytes()
    assert bajty_po_ponowieniu != bajty_zlozenia
    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'jpk.kr_pd.nadpisanie'"
    ).fetchone()[0]
    assert hashlib.sha256(bajty_po_ponowieniu).hexdigest() == json.loads(str(wpis))["plik_wynikowy"]["sha256"]


def test_faktura_offline_komunikat_bez_dosylki_nie_ma_d_12():
    # C030#4: tryb „komunikat” nie ma dosyłki (art. 106nha pkt 2), więc numeru KSeF nie ma i nie będzie.
    dekret = _faktura_wystawiona(fs_status="offline", fs_offline_przypadek="komunikat", nr_ksef=None)
    assert dekret.d_12_ksef is None


def test_faktura_offline_z_dosylka_czeka_na_numer_i_odmawia():
    # Awaria ma dosyłkę w terminie, więc brak numeru to oczekiwanie, a nie stan trwały.
    with pytest.raises(KsiegiError) as blad:
        _faktura_wystawiona(fs_status="offline", fs_offline_przypadek="awaria", nr_ksef=None)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_nr_ksef"


def test_faktura_wystawiona_bez_wiersza_faktury_nadal_odmawia():
    # Dokument `wystawienie` bez faktury w bazie nie ma stanu, na którym można oprzeć pominiecie D_12.
    with pytest.raises(KsiegiError) as blad:
        _faktura_wystawiona(fs_status=None, nr_ksef=None)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_nr_ksef"


def test_faktura_z_numerem_ksef_niesie_d_12():
    dekret = _faktura_wystawiona(fs_status="przyjeta", nr_ksef=_NUMER_KSEF)
    assert dekret.d_12_ksef == _NUMER_KSEF


def test_opisy_pol_rpd_sa_zgodne_z_xsd():
    """C030#6: opis pola w komunikacie o zerze bez potwierdzenia to dokumentacja pola z XSD
    (bez nawiasu z objaśnieniem), z małej litery. Porównanie z plikiem schematu, nie z kodem."""
    xs = "{http://www.w3.org/2001/XMLSchema}"
    dokumentacja = {}
    for element in etree.parse(str(SCHEMAT)).iter(f"{xs}element"):
        if element.get("name") in kr_pd.POLA_RPD:
            dokumentacja[element.get("name")] = element.findtext(f"{xs}annotation/{xs}documentation")
    assert sorted(dokumentacja) == sorted(kr_pd.POLA_RPD)
    for pole in kr_pd.POLA_RPD:
        opis_xsd = dokumentacja[pole].split(" (")[0]
        assert kr_pd.OPIS_POL_RPD[pole] == opis_xsd[0].lower() + opis_xsd[1:], pole


def test_dekret_po_uzupelnieniu_numeru_dokumentu_idzie_do_pliku(spolka_jpk):
    """Dekret zaksięgowany, gdy dokument miał numer, a potem numer zniknął: plik odmawia bez zapisu, a po
    uzupełnieniu numeru (ta sama usługa co okno, strona i CLI) dekret wchodzi do pliku z tym numerem jako D_4.
    Ręcznie: sprzedaż 123,00 zł (Wn 100 / Ma 700), data operacji 10.03.2026, dokument z datą 5.03.2026.
    Po uzupełnieniu D_4 = „FS/2026/8”, a jeden dekret z tym numerem w pliku.
    Na kodzie sprzed poprawki `uzupelnij_numer` nie istnieje, więc krok z uzupełnieniem pada na AttributeError.
    Odmowa pierwszego przebiegu ma kod `brak_numeru_dokumentu` i była już przed poprawką (strażnik)."""
    cfg, conn, okres_id = spolka_jpk
    dokument_id = _dokument_faktury(conn, NR_KSEF)
    _dekret_z_faktury(conn, dokument_id)
    conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE id = ?", (dokument_id,))
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        _zamknij_i_generuj(cfg, conn, okres_id)
    assert blad.value.kod == "ksiegi.jpk_kr_pd_brak_numeru_dokumentu"

    uslugi_dokumenty.uzupelnij_numer(
        cfg, conn, dokument_id, "FS/2026/8", kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    wynik = uslugi_jpk_kr_pd.generuj(
        cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU), data_wytworzenia=DATA_WYTWORZENIA
    )
    d_4 = [d["D_4"] for d in _dziennik_z_pliku(wynik.sciezka_xml.read_bytes())]
    assert d_4.count("FS/2026/8") == 1
