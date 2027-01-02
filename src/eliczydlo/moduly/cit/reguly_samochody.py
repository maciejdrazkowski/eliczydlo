"""Reguły kosztów samochodów osobowych CIT: odpis z limitem, składka, opłaty leasingu i najmu oraz używanie.

Każda część, która przekracza limit, wychodzi z kosztu i wraca jako część niepodatkowa. Kwoty pośrednie zaokrągla
się do groszy od połowy, bo przepis nie mówi inaczej, a baza trzyma grosze.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_samochody import (
    DaneOplatySamochodu,
    DaneSamochodOdpis,
    DaneUbezpieczeniaSamochodu,
    DaneUzywaniaSamochodu,
    KategoriaSamochodu,
    RodzajUmowySamochodu,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_16_1_4,
    CIT_16_1_49,
    CIT_16_1_49A,
    CIT_16_1_51,
    CIT_16_5B,
    CIT_16_5E,
    CIT_16_5F,
    CIT_16_5G,
    CIT_2018_2159_15_2,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "cit.samochod_bez_dowodu",
    "cit.samochod_wartosc",
    "cit.samochod_brak_wartosci_ubezpieczenia",
    "cit.samochod_elektryczny_dawny",
)

_KLUCZ_PODZIALU = "cit.samochod_podzial_emisji"
_KLUCZ_KAT_A = "cit.samochod_limit_kat_a"
_KLUCZ_KAT_B = "cit.samochod_limit_kat_b"
_KLUCZ_KAT_C = "cit.samochod_limit_kat_c"
_KLUCZ_KAT_C_PRZED_2026 = "cit.samochod_limit_kat_c_przed_2026"
_KLUCZ_UBEZPIECZENIA = "cit.samochod_limit_ubezpieczenia"
_KLUCZ_UDZIAL_WYLACZONY = "cit.samochod_udzial_wylaczony_51"
# Samochód elektryczny wprowadzony przed tą datą wymaga zgody Komisji Europejskiej, według DU/2018/2159 art. 15 ust. 2.
_DATA_ZGODY_KE = date(2021, 12, 24)
_BEZ_DOWODU_CO_DALEJ = "Zapisz dowód samochodu albo wybierz „pozostały samochód”."

_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str, przepisy: tuple[Podstawa, ...] = ()) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=przepisy)


def _bez_dowodu(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return _odmowa(
        "cit.samochod_bez_dowodu",
        "Limit 150 000 zł wymaga dowodu emisji CO2 poniżej 50 g na kilometr.",
        _BEZ_DOWODU_CO_DALEJ,
        pole,
        przepisy,
    )


def _sprawdz_wartosc(wartosc: Decimal, pole: str, przepisy: tuple[Podstawa, ...]) -> None:
    # Zero dzieliłoby przez zero przy udziale w limicie, więc odmowa zostaje przed liczeniem.
    if wartosc <= 0:
        raise _odmowa(
            "cit.samochod_wartosc",
            "Wartość samochodu musi być większa od zera.",
            "Wpisz wartość z umowy, faktury albo polisy.",
            pole,
            przepisy,
        )


def _udzial(
    r: Rachunek, w_limicie: bool, limit: Kwota, wartosc: Kwota, przepisy: tuple[Podstawa, ...]
) -> Kwota:
    # W limicie cały koszt, powyżej limitu proporcja limit do wartości.
    if w_limicie:
        return r.dana("udzial", "Udział w limicie", Decimal(1), Jednostka.ULAMEK)
    return r.iloraz("udzial", "Udział w limicie", limit, wartosc, przepisy=przepisy)


def _klucz_kategorii(kategoria: KategoriaSamochodu) -> str:
    match kategoria:
        case KategoriaSamochodu.ELEKTRYCZNY_WODOROWY:
            return _KLUCZ_KAT_A
        case KategoriaSamochodu.NISKOEMISYJNY:
            return _KLUCZ_KAT_B
        case KategoriaSamochodu.POZOSTALY:
            return _KLUCZ_KAT_C
        case _:
            assert_never(kategoria)


def _klucz_limitu_odpisu(r: Rachunek, d: DaneSamochodOdpis) -> str:
    # Od 1.01.2026 limit zależy od kategorii, a wcześniejszy samochód ma limit dotychczasowy.
    if r.obowiazuje(_KLUCZ_PODZIALU, d.data_wprowadzenia):
        match d.kategoria:
            case KategoriaSamochodu.ELEKTRYCZNY_WODOROWY:
                return _KLUCZ_KAT_A
            case KategoriaSamochodu.NISKOEMISYJNY:
                if d.dowod_emisji is None:
                    raise _bez_dowodu("dowod_emisji", ())
                return _KLUCZ_KAT_B
            case KategoriaSamochodu.POZOSTALY:
                return _KLUCZ_KAT_C
            case _:
                assert_never(d.kategoria)
    if d.kategoria is KategoriaSamochodu.ELEKTRYCZNY_WODOROWY and d.data_wprowadzenia < _DATA_ZGODY_KE:
        zgoda = d.elektryczny_po_zgodzie_ke
        if zgoda is None:
            raise _odmowa(
                "cit.samochod_elektryczny_dawny",
                "Nie wiadomo, czy samochód elektryczny oddano do używania po zgodzie Komisji Europejskiej.",
                "Sprawdź datę oddania i odpowiedz tak albo nie.",
                "elektryczny_po_zgodzie_ke",
                (CIT_2018_2159_15_2,),
            )
        r.ustal(
            "zgoda_ke", "Zgoda Komisji Europejskiej na samochód elektryczny", zgoda,
            "Odpowiedź z oświadczenia.", (CIT_2018_2159_15_2,),
        )
        return _KLUCZ_KAT_A if zgoda else _KLUCZ_KAT_C_PRZED_2026
    return _KLUCZ_KAT_C_PRZED_2026


def samochod_odpis(r: Rachunek, d: DaneSamochodOdpis) -> Obliczenie:
    """Koszt odpisu z limitem wartości, art. 16 ust. 1 pkt 4 i ust. 5b: najem idzie w całości do kosztu."""
    odpis = r.dana("odpis", "Odpis podatkowy", d.odpis, Jednostka.ZL)
    if d.oddawany_w_najem:
        koszt = r.roznica("odpis_koszt", "Odpis kosztem w całości", odpis)
        nkup = r.zero(
            "odpis_nkup", "Odpis niepodatkowy",
            "Samochód oddany w najem: cały odpis jest kosztem.", (CIT_16_5B,),
        )
        return r.wynik(koszt, nkup)
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa samochodu", d.wartosc_poczatkowa, Jednostka.ZL)
    _sprawdz_wartosc(d.wartosc_poczatkowa, "wartosc_samochodu", (CIT_16_1_4,))
    limit = r.przepis(_klucz_limitu_odpisu(r, d), jako="limit")
    w_limicie = r.porownaj(
        "w_limicie", "Wartość w limicie", wartosc, Relacja.NIE_WIEKSZE, limit, (CIT_16_1_4,),
    )
    udzial = _udzial(r, w_limicie, limit, wartosc, (CIT_16_1_4,))
    odpis_w_limicie = r.iloczyn("odpis_w_limicie", "Odpis według udziału", odpis, udzial, przepisy=(CIT_16_1_4,))
    koszt = r.zaokraglij(
        "odpis_koszt", "Odpis kosztem", odpis_w_limicie, Zaokraglenie.GROSZ_OD_POLOWY, (CIT_16_1_4,),
    )
    nkup = r.roznica("odpis_nkup", "Odpis niepodatkowy", odpis, koszt, przepisy=(CIT_16_1_4,))
    return r.wynik(limit, koszt, nkup)


def samochod_ubezpieczenie(r: Rachunek, d: DaneUbezpieczeniaSamochodu) -> Obliczenie:
    """Składka ponad część z limitu 150 000 zł do wartości samochodu, art. 16 ust. 1 pkt 49."""
    skladka = r.dana("skladka", "Składka na ubezpieczenie", d.skladka, Jednostka.ZL)
    wartosc = r.dana(
        "wartosc_ubezpieczenia", "Wartość przyjęta do ubezpieczenia", d.wartosc_ubezpieczenia, Jednostka.ZL,
    )
    _sprawdz_wartosc(d.wartosc_ubezpieczenia, "wartosc_ubezpieczenia", (CIT_16_1_49,))
    limit = r.przepis(_KLUCZ_UBEZPIECZENIA, jako="limit")
    w_limicie = r.porownaj("w_limicie", "Wartość w limicie", wartosc, Relacja.NIE_WIEKSZE, limit, (CIT_16_1_49,))
    udzial = _udzial(r, w_limicie, limit, wartosc, (CIT_16_1_49,))
    skladka_w_limicie = r.iloczyn(
        "skladka_w_limicie", "Składka według udziału", skladka, udzial, przepisy=(CIT_16_1_49,),
    )
    koszt = r.zaokraglij(
        "skladka_koszt", "Składka kosztem", skladka_w_limicie, Zaokraglenie.GROSZ_OD_POLOWY, (CIT_16_1_49,),
    )
    nkup = r.roznica("skladka_nkup", "Składka niepodatkowa", skladka, koszt, przepisy=(CIT_16_1_49,))
    return r.wynik(koszt, nkup)


def samochod_oplaty(r: Rachunek, d: DaneOplatySamochodu) -> Obliczenie:
    """Opłaty leasingu i najmu, art. 16 ust. 1 pkt 49a i ust. 5a do 5e. Limit bierze się z kategorii, bez dotychczasowego."""
    najem_krotki = d.umowa is RodzajUmowySamochodu.NAJEM_LUB_PODOBNA and d.krocej_niz_6_miesiecy
    if najem_krotki:
        # Krótki najem liczy wartość z polisy, a brak jej to odmowa, bo bez niej nie ma udziału.
        if d.wartosc_ubezpieczenia is None:
            raise _odmowa(
                "cit.samochod_brak_wartosci_ubezpieczenia",
                "Przy umowie krótszej niż 6 miesięcy liczy się wartość z polisy.",
                "Wpisz wartość przyjętą do ubezpieczenia.",
                "wartosc_ubezpieczenia",
                (CIT_16_1_49A,),
            )
        wartosc_uzyta = d.wartosc_ubezpieczenia
        pole_wartosci = "wartosc_ubezpieczenia"
    else:
        wartosc_uzyta = d.wartosc_samochodu
        pole_wartosci = "wartosc_samochodu"
    _sprawdz_wartosc(wartosc_uzyta, pole_wartosci, (CIT_16_1_49A,))
    if d.kategoria is KategoriaSamochodu.NISKOEMISYJNY and d.dowod_emisji is None:
        raise _bez_dowodu("dowod_emisji", (CIT_16_1_49A,))

    przepisy = (CIT_16_1_49A, CIT_16_5E)
    wartosc = r.dana("wartosc", "Wartość samochodu do limitu", wartosc_uzyta, Jednostka.ZL)
    limit = r.przepis(_klucz_kategorii(d.kategoria), jako="limit")
    w_limicie = r.porownaj("w_limicie", "Wartość w limicie", wartosc, Relacja.NIE_WIEKSZE, limit, przepisy)
    udzial = _udzial(r, w_limicie, limit, wartosc, przepisy)

    splata = r.dana("splata", "Spłata wartości samochodu", d.splata_wartosci, Jednostka.ZL)
    if d.umowa is RodzajUmowySamochodu.LEASING:
        # W leasingu odsetki nie są ograniczone limitem, więc idą do kosztu w całości.
        podstawa = splata
        odsetki = r.dana("odsetki", "Pozostała opłata leasingu, bez limitu", d.pozostala_oplata, Jednostka.ZL)
        koszt_stale: tuple[Kwota, ...] = (odsetki,)
    else:
        pozostala = r.dana("pozostala", "Pozostała opłata najmu", d.pozostala_oplata, Jednostka.ZL)
        podstawa = r.suma("podstawa_najmu", "Spłata i pozostała opłata najmu", splata, pozostala, przepisy=przepisy)
        koszt_stale = ()
    czesc_limitu = r.iloczyn("czesc_limitu", "Część według limitu", podstawa, udzial, przepisy=przepisy)
    koszt_limitu = r.zaokraglij("koszt_limitu", "Część kosztem", czesc_limitu, Zaokraglenie.GROSZ_OD_POLOWY, przepisy)
    nkup_limitu = r.roznica("nkup_limitu", "Część niepodatkowa", podstawa, koszt_limitu, przepisy=przepisy)

    eksploatacja = r.dana("eksploatacja", "Eksploatacja samochodu", d.eksploatacja, Jednostka.ZL)
    if d.uzytek_mieszany:
        wylaczony = r.przepis(_KLUCZ_UDZIAL_WYLACZONY)
        eksploatacja_wylaczona = r.iloczyn(
            "eksploatacja_wylaczona", "Eksploatacja według udziału wyłączonego", eksploatacja, wylaczony,
            przepisy=(CIT_16_1_51, CIT_16_5F),
        )
        nkup_eksploatacji = r.zaokraglij(
            "nkup_eksploatacji", "Eksploatacja niepodatkowa", eksploatacja_wylaczona,
            Zaokraglenie.GROSZ_OD_POLOWY, (CIT_16_1_51, CIT_16_5F),
        )
    else:
        nkup_eksploatacji = r.zero(
            "nkup_eksploatacji", "Eksploatacja niepodatkowa",
            "Użytek nie jest mieszany, więc eksploatacja jest kosztem w całości.", (CIT_16_1_51,),
        )
    koszt_eksploatacji = r.roznica(
        "koszt_eksploatacji", "Eksploatacja kosztem", eksploatacja, nkup_eksploatacji, przepisy=(CIT_16_1_51,),
    )

    koszt = r.suma("oplata_koszt", "Opłaty kosztem", koszt_limitu, *koszt_stale, koszt_eksploatacji, przepisy=przepisy)
    nkup = r.suma("oplata_nkup", "Opłaty niepodatkowe", nkup_limitu, nkup_eksploatacji, przepisy=przepisy)
    return r.wynik(koszt, nkup)


def samochod_uzywanie(r: Rachunek, d: DaneUzywaniaSamochodu) -> Obliczenie:
    """Używanie samochodu, art. 16 ust. 1 pkt 51 i ust. 5f, 5g: użytek mieszany wyłącza 25 % wydatków."""
    wydatki = r.dana("wydatki", "Wydatki na używanie samochodu", d.wydatki, Jednostka.ZL)
    mieszany = (not d.tylko_firmowo) or (not d.ewidencja_vat and not d.zwolniony_z_ewidencji)
    r.ustal(
        "uzytek_mieszany", "Użytek mieszany", mieszany,
        "Mieszany, gdy nie tylko firmowo albo gdy nie ma ewidencji i podatnik nie jest z niej zwolniony.",
        (CIT_16_5F, CIT_16_5G),
    )
    if mieszany:
        udzial = r.przepis(_KLUCZ_UDZIAL_WYLACZONY)
        wylaczone = r.iloczyn(
            "wydatki_wylaczone", "Wydatki według udziału wyłączonego", wydatki, udzial,
            przepisy=(CIT_16_1_51, CIT_16_5F),
        )
        nkup = r.zaokraglij(
            "wydatki_nkup", "Wydatki niepodatkowe", wylaczone, Zaokraglenie.GROSZ_OD_POLOWY,
            (CIT_16_1_51, CIT_16_5F),
        )
    else:
        nkup = r.zero(
            "wydatki_nkup", "Wydatki niepodatkowe",
            "Użytek tylko firmowy albo zwolniony z ewidencji: wydatki są kosztem w całości.", (CIT_16_5G,),
        )
    koszt = r.roznica("wydatki_koszt", "Wydatki kosztem", wydatki, nkup, przepisy=(CIT_16_1_51,))
    return r.wynik(koszt, nkup)


WYBOR_SAMOCHOD_ODPIS: Wybor[DaneSamochodOdpis] = Wybor(
    klucz="cit.samochod_odpis",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=samochod_odpis, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_SAMOCHOD_UBEZPIECZENIE: Wybor[DaneUbezpieczeniaSamochodu] = Wybor(
    klucz="cit.samochod_ubezpieczenie",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=samochod_ubezpieczenie, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_SAMOCHOD_OPLATY: Wybor[DaneOplatySamochodu] = Wybor(
    klucz="cit.samochod_oplaty",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=samochod_oplaty, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_SAMOCHOD_UZYWANIE: Wybor[DaneUzywaniaSamochodu] = Wybor(
    klucz="cit.samochod_uzywanie",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=samochod_uzywanie, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[
    Wybor[DaneSamochodOdpis]
    | Wybor[DaneUbezpieczeniaSamochodu]
    | Wybor[DaneOplatySamochodu]
    | Wybor[DaneUzywaniaSamochodu],
    ...,
] = (
    WYBOR_SAMOCHOD_ODPIS,
    WYBOR_SAMOCHOD_UBEZPIECZENIE,
    WYBOR_SAMOCHOD_OPLATY,
    WYBOR_SAMOCHOD_UZYWANIE,
)
