"""JPK_KR_PD(1): generator XML i podgląd na syntetycznym dokumencie.

Dane składa test z dataclass, bez bazy, więc sprawdza sam `buduj_xml`,
walidację XSD i podgląd sum. Ścieżki z bazą (`zbierz`, odmowy przed
zapisem) mają własne testy webowe i architektury. Ten plik pilnuje, że
dokument, który program wypuszcza, przechodzi schemat MF, a podgląd
czyta z niego te same liczby, które go zbudowały.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import kr_pd
from eliczydlo.podatki import cit as podatki_cit
from tests.conftest import NIP_TESTOWY

SCHEMAT = SCHEMATY_XSD_DOMYSLNE / kr_pd.NAZWA_SCHEMATU
WALIDATOR = WalidatorXSD(SCHEMAT)
DATA_WYTWORZENIA = datetime(2026, 2, 1, 10, 0, 0)


def _dane(*, obroty_wn_konta_400: int = 12300) -> kr_pd.DaneKrPd:
    """Jeden dekret: zakup 123,00 zł, Wn 400 / Ma 201. Wartości ZOiS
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
            kr_pd.ZapisKr(lp=2, opis="Zakup usług", konto="201", strona="Ma", kwota_grosze=12300),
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
            konto="201",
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
    katalog = set(podatki_cit.RODZAJE_ROZNIC) - {podatki_cit.RODZAJ_AMORTYZACJA}
    assert set(kr_pd.POLE_RODZAJU_ROZNICY) == katalog
    for rodzaj, pole in kr_pd.POLE_RODZAJU_ROZNICY.items():
        assert kr_pd._pole_korekty(rodzaj, "zwieksza") == pole
        assert kr_pd._pole_korekty(rodzaj, "zmniejsza") == pole


def test_amortyzacja_idzie_po_kierunku_do_k5_albo_k8():
    assert kr_pd._pole_korekty(podatki_cit.RODZAJ_AMORTYZACJA, "zwieksza") == "K_5"
    assert kr_pd._pole_korekty(podatki_cit.RODZAJ_AMORTYZACJA, "zmniejsza") == "K_8"


def test_rozjazd_dziennika_i_zois_trafia_do_niezgodnosci_podgladu():
    # Obrót Wn konta 400 w ZOiS inny niż suma Wn w dzienniku: podgląd
    # musi to pokazać, zamiast przepuścić plik jako zgodny.
    podglad = kr_pd.podglad(_xml(_dane(obroty_wn_konta_400=99999)))
    assert podglad.niezgodnosci, "rozjazd dziennika z ZOiS nie trafił do niezgodności"
