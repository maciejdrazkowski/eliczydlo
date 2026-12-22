"""JPK_KR_PD(1): generator XML i podgląd na syntetycznym dokumencie.

Dane składa test z dataclass, bez bazy, więc sprawdza sam `buduj_xml`,
walidację XSD i podgląd sum. Ścieżki z bazą (`zbierz`, odmowy przed
zapisem) mają własne testy webowe i architektury. Ten plik pilnuje, że
dokument, który program wypuszcza, przechodzi schemat MF, a podgląd
czyta z niego te same liczby, które go zbudowały.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import BazaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import kr_pd
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi import ksiegi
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
        d_3_kontrahent=None,
        d_4="FV 1/01/2026",
        d_5="Zakup usług",
        d_6=date(2026, 1, 15),
        d_7=date(2026, 1, 15),
        d_8=date(2026, 1, 15),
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
        osoba_odpowiedzialna="Jan Testowy",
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


@pytest.fixture
def spolka_jpk(tmp_path: Path):
    """Spółka sp_zoo z zamkniętym pierwszym okresem: plan kont, polityka,
    znaczniki kont. Dekrety dokłada test. Zwraca (cfg, conn, okres_id)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(_ROK, 1, 1),
        forma_prawna="sp_zoo",
    )
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy(_KONTEKST_TESTU)
    ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(_ROK, 1, 1))
    okres_id = ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(_ROK),
        data_od=date(_ROK, 1, 1), data_do=date(_ROK, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(_ROK, 1, 1))
    ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(_ROK, 1, 1),
        uchwala_data=date(_ROK - 1, 12, 15),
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


def _potwierdz_wszystkie_zera(cfg, conn, okres_id) -> None:
    """Potwierdza zera i zakres, tak jak robi to właściciel przed generowaniem.
    Zakresy są tu jawnie, bo spółka testowa nie jest CIT estońskim ani Załącznikiem 3."""
    zera = [pole for pole in kr_pd.POLA_RPD]
    uslugi_jpk_kr_pd.potwierdz_zera(
        cfg, conn, okres_id, zera, kontekst=kontekst_testowy(_KONTEKST_TESTU)
    )
    uslugi_jpk_kr_pd.potwierdz_zakres(
        cfg, conn, okres_id, list(uslugi_jpk_kr_pd.ZAKRESY_NIEWYKRYWALNE),
        kontekst=kontekst_testowy(_KONTEKST_TESTU),
    )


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
    #   K_1, K_3, K_5, K_6 bez źródła w ewidencji: zero, potwierdzone w dzienniku.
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


KONTRAHENT_NIP = "5260250274"
NR_KSEF = "5260250274-20260305-AB12CD-34EF56-7F"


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
    # Policzone RĘCZNIE z faktury i dekretu: D_3 i T_1 = NIP kontrahenta 5260250274, D_4 = FS/2026/7,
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
    # `os.replace` pada po zapisie tymczasowym: stary plik zostaje, `.tmp` znika.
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

    monkeypatch.setattr(uslugi_jpk_kr_pd.os, "replace", padnij)
    with pytest.raises(OSError, match="przerwano"):
        uslugi_jpk_kr_pd.generuj(
            cfg, conn, okres_id, kontekst=kontekst_testowy(_KONTEKST_TESTU),
            data_wytworzenia=DATA_WYTWORZENIA, nadpisz=True,
        )
    assert pierwszy.sciezka_xml.read_bytes() == bajty_przed
    assert not pierwszy.sciezka_xml.with_name(pierwszy.sciezka_xml.name + ".tmp").exists()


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
    """Właściciel spółki ma dostać czynność dla siedziby i osoby odpowiedzialnej
    już przy zakładaniu, a nie dopiero przy pierwszym pliku. Lista braków to
    ta sama odmowa, którą zwróci generator (sprawdzana wywołaniem właściwości)."""
    cfg, _conn, _okres_id = spolka_jpk
    etykiety = {etykieta for etykieta, _wlasciwosc in inicjacja._POLA_WYMAGANE_FORMY["sp_zoo"]}
    assert any("siedziba_" in e for e in etykiety)
    assert "[firma] osoba_odpowiedzialna" in etykiety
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
    assert "[firma] osoba_odpowiedzialna" in braki, braki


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
