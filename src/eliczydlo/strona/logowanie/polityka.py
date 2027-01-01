"""Polityka logowania: dławienie haseł, blokada po złym drugim składniku i czasy sesji.

Wartości są przepisane z zasad programu starego, żeby na nowej stronie działały tak samo.
Stałe, a nie konfiguracja, bo zmiana progu zmienia bezpieczeństwo konta.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta

#: Od którego błędnego hasła z jednego klucza adresu działa opóźnienie.
PROG_DLAWIENIA = 3
#: Opóźnienie po 3. błędzie; każdy następny błąd je podwaja.
OPOZNIENIE_BAZOWE = timedelta(seconds=5)
OPOZNIENIE_MAKS = timedelta(minutes=15)
#: Jak daleko wstecz liczą się błędy hasła z adresu.
OKNO_DLAWIENIA = timedelta(hours=24)

#: Złe drugie składniki po poprawnym haśle, po których konto się blokuje.
BLEDY_DRUGIEGO_DO_BLOKADY = 5
CZAS_BLOKADY = timedelta(minutes=15)
#: Po jakim czasie pobrana próba drugiego składnika bez rozstrzygnięcia (padł proces) liczy się jak błąd
#: i rozlicza się blokadą. Krótszy czas zostawiłby próby trwające naprawdę jako zawieszone.
CZAS_ZAWIESZENIA_PROBY = timedelta(seconds=60)

#: Bezczynność i czas bezwzględny sesji zalogowanej.
BEZCZYNNOSC = timedelta(minutes=30)
SESJA_MAKS = timedelta(hours=12)
#: Ile czasu po poprawnym haśle jest na drugi składnik.
CZAS_NA_DRUGI_SKLADNIK = timedelta(minutes=5)


def klucz_adresu(adres: str) -> str:
    """Jednostka dławienia: adres IPv4 albo prefiks `/64` adresu IPv6.

    IPv6 z osadzonym IPv4 liczy się jak ten IPv4. Błędny napis to `ValueError`.
    """
    ip = ipaddress.ip_address(adres.strip())
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{ip}/64", strict=False))
    return str(ip)


def opoznienie(liczba_bledow: int) -> timedelta:
    """Ile odczekać od ostatniego błędu, mając `liczba_bledow` błędnych haseł w oknie."""
    if liczba_bledow < PROG_DLAWIENIA:
        return timedelta(0)
    wykladnik = min(liczba_bledow - PROG_DLAWIENIA, 16)
    return min(OPOZNIENIE_BAZOWE * (1 << wykladnik), OPOZNIENIE_MAKS)


def dozwolona_od(bledy: list[datetime]) -> datetime | None:
    """Chwila, od której wolno spróbować hasła z tego adresu, albo `None`, gdy już wolno.

    `bledy` to chwile błędnych haseł, najstarsze pierwsze.
    """
    if not bledy:
        return None
    czekaj = opoznienie(len(bledy))
    if not czekaj:
        return None
    return bledy[-1] + czekaj
