"""Prawdziwe połączenie SMTP (`siec_test`) — tylko nawiązanie sesji.

Test łączy się z serwerem pocztowym z `config.toml [mail]` (STARTTLS albo
SSL, według `bezpieczenstwo`), wydaje `EHLO` i kończy połączenie. NIE
loguje się, NIE wysyła niczego — walidacja hasła i treści listu jest w
testach na atrapie (`tests/test_mail.py`). To dowód, że host, port i
sposób szyfrowania są składalne, a nie że konto istnieje.

Bez sekcji `[mail]` w configu test się pomija (`pytest.skip`), zamiast
przechodzić na zielono udając sprawdzanie.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.siec_test


def test_polaczenie_z_serwerem_poczty_z_configu() -> None:
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import mail as uslugi_mail
    from eliczydlo.uslugi.mail import ustawienia_mail

    try:
        cfg = core_config.wczytaj()
    except Exception as blad:  # noqa: BLE001 - komunikat leci do skipa
        pytest.skip(f"Nie da się wczytać config.toml: {blad}")
    try:
        ust = ustawienia_mail(cfg)
    except Exception as blad:  # noqa: BLE001
        pytest.skip(f"config.toml nie ma sekcji [mail]: {blad}")
    if ust.host.endswith(".example"):
        pytest.skip(
            f"[mail] host = {ust.host!r} to przykładowa, fikcyjna domena z "
            "wzorca config.toml — wpisz serwer pocztowy dostawcy, żeby ten "
            "test miał co sprawdzać."
        )

    # Ta sama funkcja co wysyłka: test ma sprawdzać to, co wysyłka, łącznie z proxy z HTTPS_PROXY.
    polaczenie = uslugi_mail._polacz(ust, 30.0)
    try:
        odpowiedz = polaczenie.ehlo()
        assert 200 <= odpowiedz[0] <= 299, f"EHLO odrzucone: {odpowiedz}"
    finally:
        polaczenie.quit()
