"""Polityka blokady i sesji.

Błędne hasło NIE blokuje konta, tylko dławi adres: od 3. błędu z tego
samego IPv4 albo z tej samej sieci IPv6 `/64` (jeden abonent ma zwykle
całą `/64`) każda kolejna próba musi poczekać, coraz dłużej. Twarda
blokada konta zapada dopiero po poprawnym haśle i 5 złych drugich
składnikach, bo to znaczy, że hasło wyciekło. Zdejmuje ją czas albo
`eliczydlo web konto-odblokuj`.

Wartości są (zatwierdzone z planem), nie
ustawieniem do zgadywania — dlatego stoją tu jako stałe, a nie w configu.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta

#: Od którego błędnego hasła z jednego klucza adresu działa opóźnienie.
PROG_DLAWIENIA = 3
#: Opóźnienie po 3. błędzie; każdy następny błąd je podwaja.
OPOZNIENIE_BAZOWE = timedelta(seconds=5)
#: Górna granica opóźnienia jednej próby.
OPOZNIENIE_MAKS = timedelta(minutes=15)
#: Jak daleko wstecz liczą się błędy (i od ostatniego sukcesu z adresu).
OKNO_DLAWIENIA = timedelta(hours=24)

#: Złe drugie składniki po poprawnym haśle, po których konto się blokuje.
BLEDY_DRUGIEGO_DO_BLOKADY = 5
CZAS_BLOKADY = timedelta(minutes=15)
#: Po jakim czasie pobrana próba drugiego składnika bez rozstrzygnięcia
#: (padł proces) liczy się jak błąd i rozlicza się blokadą.
CZAS_ZAWIESZENIA_PROBY = timedelta(seconds=60)

# Sesja: bezczynność i czas bezwzględny.
BEZCZYNNOSC = timedelta(minutes=30)
SESJA_MAKS = timedelta(hours=12)
#: Ile czasu po poprawnym haśle jest na drugi składnik.
CZAS_NA_DRUGI_SKLADNIK = timedelta(minutes=5)
#: Ważność jednorazowego linku rejestracji drugiego składnika.
WAZNOSC_LINKU_REJESTRACJI = timedelta(minutes=15)


def klucz_adresu(adres: str) -> str:
    """Jednostka dławienia: adres IPv4 albo prefiks `/64` adresu IPv6.
    IPv6 z osadzonym IPv4 (`::ffff:a.b.c.d`) liczy się jak ten IPv4.
    `ValueError`, gdy napis nie jest adresem IP."""
    ip = ipaddress.ip_address(adres.strip())
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{ip}/64", strict=False))
    return str(ip)


def opoznienie(liczba_bledow: int) -> timedelta:
    """Ile trzeba odczekać od ostatniego błędu, mając `liczba_bledow`
    błędnych haseł w oknie. Zero przed progiem."""
    if liczba_bledow < PROG_DLAWIENIA:
        return timedelta(0)
    wykladnik = min(liczba_bledow - PROG_DLAWIENIA, 16)
    return min(OPOZNIENIE_BAZOWE * (1 << wykladnik), OPOZNIENIE_MAKS)


def dozwolona_od(bledy: list[datetime]) -> datetime | None:
    """Chwila, od której wolno spróbować hasła z tego klucza adresu, albo
    `None`, gdy już wolno. `bledy` — chwile błędnych haseł, najstarsze
    pierwsze (`konta.magazyn.bledne_hasla_adresu`)."""
    if not bledy:
        return None
    czekaj = opoznienie(len(bledy))
    if not czekaj:
        return None
    return bledy[-1] + czekaj
