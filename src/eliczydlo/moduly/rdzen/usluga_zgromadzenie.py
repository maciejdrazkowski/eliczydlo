"""Usługa zgromadzenia wspólników spółki z o.o.: zwołanie i zgody, pełnomocnictwo, termin dokumentów, porządek obrad i strata kapitału.

Odczyty nic nie zapisują, a kwoty z polecenia sprawdza się przed liczeniem.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_zgromadzenie import (
    DaneStraty,
    DaneZadania,
    DaneZgody,
    DanePelnomocnika,
    DanePorzadku,
    DaneZwolania,
    FormaZgody,
    SprawdzPelnomocnika,
    SprawdzPorzadek,
    SprawdzStrate,
    SprawdzTerminDokumentow,
    SprawdzZwolanie,
    ZawiadomienieWspolnika,
)
from eliczydlo.moduly.rdzen.reguly_zgromadzenie import (
    W_PELNOMOCNIK,
    W_PORZADEK,
    W_STRATA,
    W_WYDANIE,
    W_ZGODA,
    W_ZWOLANIE,
)
from eliczydlo.moduly.rdzen.usluga_kapital import kapital_zakladowy
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import udzialy_na_dzien
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_kwoty
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

_GROSZ = Decimal("0.01")


def sprawdz_zwolanie(k: Kontekst, p: SprawdzZwolanie) -> WynikRejestru:
    zawiadomienia = tuple(
        ZawiadomienieWspolnika(
            udzialowiec_id=wyslane.udzialowiec_id,
            sposob=wyslane.sposob,
            wyslano=wyslane.wyslano,
            zgoda_wazna=_zgoda_wazna(k, wyslane.forma_zgody, p.umowa_wymaga_pisemnej, wyslane.dzien_zgody),
        )
        for wyslane in p.zawiadomienia
    )
    obliczenie = policz(
        W_ZWOLANIE,
        DaneZwolania(zawiadomienia=zawiadomienia),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    wyslac_do = _data_ustalenia(obliczenie, "wyslac_do")
    zdanie = f"Zawiadomienia wysłać do {wyslac_do:%d.%m.%Y}."
    wyslani = {wyslane.udzialowiec_id for wyslane in p.zawiadomienia}
    uwagi = [
        f"Nie wpisano zawiadomienia dla: {wspolnik.nazwa}."
        for wspolnik in udzialy_na_dzien(k, p.dzien)
        if not wspolnik.to_spolka and wspolnik.udzialowiec_id not in wyslani
    ]
    return WynikRejestru(obliczenie=obliczenie, zdanie=" ".join([zdanie, *uwagi]))


def sprawdz_pelnomocnika(k: Kontekst, p: SprawdzPelnomocnika) -> WynikRejestru:
    obliczenie = policz(
        W_PELNOMOCNIK,
        DanePelnomocnika(
            forma=p.forma,
            umowa_wymaga_pisemnej=p.umowa_wymaga_pisemnej,
            czlonek_zarzadu_lub_pracownik=p.czlonek_zarzadu_lub_pracownik,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    return WynikRejestru(obliczenie=obliczenie, zdanie="Pełnomocnictwo jest ważne na zgromadzenie.")


def dokumenty_termin(k: Kontekst, p: SprawdzTerminDokumentow) -> WynikRejestru:
    obliczenie = policz(W_WYDANIE, DaneZadania(), cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    wydac_do = _data_ustalenia(obliczenie, "wydac_do")
    zdanie = f"Dokumenty wydaj do {wydac_do:%d.%m.%Y}."
    if k.zegar.dzis() > wydac_do:
        zdanie = f"{zdanie} Termin wydania dokumentów minął."
    return WynikRejestru(obliczenie=obliczenie, zdanie=zdanie)


def sprawdz_porzadek(k: Kontekst, p: SprawdzPorzadek) -> WynikRejestru:
    _wymagaj_pelnych_groszy(p.wynik_roku, "wynik_roku")
    obliczenie = policz(
        W_PORZADEK,
        DanePorzadku(
            rodzaje=tuple(punkt.rodzaj for punkt in p.punkty),
            wynik_roku=p.wynik_roku,
            podzial_poza_zgromadzeniem=p.podzial_poza_zgromadzeniem,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    brakujace = [u.nazwa for u in obliczenie.ustalenia if u.klucz.startswith("brakuje.")]
    if brakujace:
        zdanie = "Porządek obrad nie jest pełny. " + " ".join(f"{nazwa}." for nazwa in brakujace)
    else:
        zdanie = "Porządek obrad ma wszystkie wymagane uchwały."
    return WynikRejestru(obliczenie=obliczenie, zdanie=zdanie)


def sprawdz_strate(k: Kontekst, p: SprawdzStrate) -> WynikRejestru:
    wymagaj_kwoty(p.strata_roku, "strata_roku")
    wymagaj_kwoty(p.straty_ubiegle, "straty_ubiegle")
    wymagaj_kwoty(p.kapital_zapasowy, "kapital_zapasowy")
    wymagaj_kwoty(p.kapitaly_rezerwowe, "kapitaly_rezerwowe")
    obliczenie = policz(
        W_STRATA,
        DaneStraty(
            strata_roku=p.strata_roku,
            straty_ubiegle=p.straty_ubiegle,
            kapital_zapasowy=p.kapital_zapasowy,
            kapitaly_rezerwowe=p.kapitaly_rezerwowe,
            kapital_zakladowy=kapital_zakladowy(k, p.dzien),
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    if _bool_ustalenia(obliczenie, "zwolac_niezwlocznie"):
        zdanie = "Strata przewyższa próg: zarząd zwołuje zgromadzenie niezwłocznie."
    else:
        zdanie = "Strata nie przewyższa progu: zgromadzenia o dalszym istnieniu spółki nie trzeba zwoływać."
    return WynikRejestru(obliczenie=obliczenie, zdanie=zdanie)


def _zgoda_wazna(k: Kontekst, forma: FormaZgody, umowa_wymaga_pisemnej: bool, dzien_zgody: date | None) -> bool:
    # Bez formy albo bez dnia zgody nie ma czego oceniać, więc zgoda jest nieważna.
    if forma is FormaZgody.BRAK or dzien_zgody is None:
        return False
    obliczenie = policz(
        W_ZGODA,
        DaneZgody(forma=forma, umowa_wymaga_pisemnej=umowa_wymaga_pisemnej),
        cechy=k.firma.na_dzien(dzien_zgody),
        na_dzien=dzien_zgody,
        przepisy=k.przepisy,
    )
    return _bool_ustalenia(obliczenie, "zgoda_wazna")


def _wymagaj_pelnych_groszy(kwota: Decimal, pole: str) -> None:
    # Wynik roku może być ujemny, więc sprawdza się tylko pełne grosze.
    if kwota != kwota.quantize(_GROSZ):
        raise Odmowa(
            kod="rdzen.kwota_bledna",
            komunikat="Kwota ma mieć pełne grosze.",
            co_dalej="Popraw kwotę.",
            pole=pole,
        )


def _data_ustalenia(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą, to błąd programu.")
    return wartosc


def _bool_ustalenia(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą albo fałszem, to błąd programu.")
    return wartosc
