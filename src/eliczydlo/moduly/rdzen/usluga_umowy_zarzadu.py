"""Usługa umowy z członkiem zarządu, oświadczenia jedynego wspólnika i zakazu konkurencji.

Odczyty nic nie zapisują. Skład zarządu i księgę udziałów czytają usługi ich modułów.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_ksiega_udzialow, usluga_zarzad
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import StanUdzialow
from eliczydlo.moduly.rdzen.dane_umowy_zarzadu import (
    DaneKonkurencji,
    DaneKontroliUmowy,
    DaneOswiadczenia,
    DaneUmowyZarzadu,
    SprawdzKonkurencje,
    SprawdzOswiadczenie,
)
from eliczydlo.moduly.rdzen.dane_zarzad import CzlonekZarzadu
from eliczydlo.moduly.rdzen.reguly_umowy_zarzadu import W_KONKURENCJA, W_OSWIADCZENIE, W_UMOWA_ZARZADU
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_udzialowcow",
    "rdzen.czlonek_bez_osoby",
    "rdzen.nie_czlonek_zarzadu",
)


def jedyny_wspolnik(k: Kontekst, dzien: date) -> StanUdzialow | None:
    """Wspólnik, gdy na dzień jest tylko jeden poza udziałami własnymi spółki, inaczej None."""
    stany = usluga_ksiega_udzialow.udzialy_na_dzien(k, dzien)
    if not stany:
        raise Odmowa(
            "rdzen.brak_udzialowcow",
            "W księdze udziałów nie ma wspólników.",
            "Dodaj wspólników i objęcie udziałów.",
        )
    wspolnicy: dict[int, StanUdzialow] = {}
    for stan in stany:
        if not stan.to_spolka:
            # Jeden wspólnik może mieć kilka wierszy, a jego dane osobowe są w każdym takie same.
            wspolnicy.setdefault(stan.udzialowiec_id, stan)
    if len(wspolnicy) != 1:
        return None
    return next(iter(wspolnicy.values()))


def sprawdz_umowe_z_zarzadem(k: Kontekst, p: DaneUmowyZarzadu) -> Obliczenie:
    cechy = k.firma.na_dzien(p.dzien)
    jedyny = False
    if cechy.forma is Forma.SPOLKA_ZOO:
        zarzad = usluga_zarzad.zarzad_na_dzien(k, p.dzien)
        # Dane wspólnika i członka zarządu sprawdza się przed tym, czy osoba z polecenia jest w zarządzie.
        jedyny = _jedyny_wspolnik_i_zarzad(k, p.dzien, zarzad)
        if p.osoba_id not in {czlonek.osoba_id for czlonek in zarzad}:
            raise Odmowa(
                "rdzen.nie_czlonek_zarzadu",
                "Ta osoba nie jest w zarządzie w tym dniu.",
                "Sprawdź osobę i dzień umowy.",
                pole="osoba_id",
            )
    dane = DaneKontroliUmowy(
        jedyny_wspolnik_i_zarzad=jedyny,
        reprezentant=p.reprezentant,
        forma=p.forma,
        wynagrodzenie=p.wynagrodzenie,
        wynagrodzenie_maks=p.wynagrodzenie_maks,
    )
    return policz(W_UMOWA_ZARZADU, dane, cechy=cechy, na_dzien=p.dzien, przepisy=k.przepisy)


def sprawdz_oswiadczenie(k: Kontekst, p: SprawdzOswiadczenie) -> Obliczenie:
    cechy = k.firma.na_dzien(p.dzien)
    jedyny = cechy.forma is Forma.SPOLKA_ZOO and jedyny_wspolnik(k, p.dzien) is not None
    dane = DaneOswiadczenia(jedyny_wspolnik=jedyny, forma=p.forma)
    return policz(W_OSWIADCZENIE, dane, cechy=cechy, na_dzien=p.dzien, przepisy=k.przepisy)


def sprawdz_konkurencje(k: Kontekst, p: SprawdzKonkurencje) -> Obliczenie:
    dane = DaneKonkurencji(
        spolka_osobowa_lub_organ=p.spolka_osobowa_lub_organ,
        udzial=p.udzial,
        powoluje_zarzad=p.powoluje_zarzad,
        zgoda=p.zgoda,
    )
    return policz(W_KONKURENCJA, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)


def _jedyny_wspolnik_i_zarzad(k: Kontekst, dzien: date, zarzad: tuple[CzlonekZarzadu, ...]) -> bool:
    wspolnik = jedyny_wspolnik(k, dzien)
    if wspolnik is None or not wspolnik.osoba_fizyczna or len(zarzad) != 1:
        return False
    # Wspólnik bez osoby kartoteki odmawia już tu, w usłudze księgi udziałów.
    osoba_wspolnika = usluga_ksiega_udzialow.osoba_udzialowca(k, wspolnik.udzialowiec_id)
    czlonek = zarzad[0]
    if czlonek.osoba_id is None:
        raise Odmowa(
            "rdzen.czlonek_bez_osoby",
            "Ten członek zarządu nie jest połączony z kartoteką osób.",
            "Wybierz osobę przy członku zarządu.",
            pole="osoba_id",
        )
    return osoba_wspolnika == czlonek.osoba_id
