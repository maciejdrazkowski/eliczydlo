"""Pomocniki testów ekranów (kartoteki, księgi handlowe, centrum).

Skutek operacji sprawdza się w bazie podmiotu piaskownicy (`wiersze`,
`liczba_dziennika`), nie po kodzie odpowiedzi."""

from __future__ import annotations

import re
from typing import Any

from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import sesja as sesja_bazy

TOKEN = "token-operacji-0123456789abcdef"
_NIP_ODBIORCY = "1111111111"
_NIP_DOSTAWCY = "2222222222"


def wiersze(ustawienia: Any, sql: str, parametry: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return [tuple(w) for w in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()


def liczba_dziennika(ustawienia: Any, operacja: str) -> int:
    return int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,))[0][0])


def token_formularza(html: str, akcja: str) -> str:
    """Token operacji z formularza o danym `action`. Szukanie kończy się na jego `</form>`: token
    z następnego formularza na stronie nie należy do tego przycisku, a bez tego domknięcia test
    przechodzi mimo usuniętego pola."""
    poczatek = html.index(f'action="{akcja}"')
    koniec = html.index("</form>", poczatek)
    trafienie = re.search(r'name="token_operacji" value="([^"]+)"', html[poczatek:koniec])
    assert trafienie, f"formularz {akcja} bez token_operacji"
    return trafienie.group(1)


def tekst_widoczny(html: str) -> str:
    return re.sub(r"[^\S\u202f]+", " ", re.sub(r"<[^>]+>", " ", html))


def odnowiony_token(html: str, id_pola: str) -> str:
    """Nowy token z pola, które odpowiedź wstawia przez `hx-swap-oob` (`odnow_token`). Bez niego formularz
    zostaje ze starym tokenem i kolejne wysłanie z innymi danymi wraca jako powtórka wyniku pierwszego."""
    znacznik = f'id="{id_pola}" name="token_operacji" value="'
    assert znacznik in html and 'hx-swap-oob="true"' in html, html
    return html.split(znacznik, 1)[1].split('"', 1)[0]


def zasiej_ksiegi(conn: Any, nip: str, rok: int = 2026) -> None:
    """Okres obrotowy, plan kont, polityka, bilans otwarcia i trzy dekrety
    (ten sam scenariusz co `test_gui_sprawozdanie._zasiej_sprawozdanie`:
    bilans, który się domyka, z niezerowym wynikiem)."""
    from datetime import date
    from decimal import Decimal

    from eliczydlo.ksiegi.dziennik import PozycjaDekretu
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
    from tests.conftest import kontekst_testowy

    start, koniec = date(rok, 1, 1), date(rok, 12, 31)
    kontekst = kontekst_testowy(reason="zasiew ksiąg strony", nip=nip)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa=str(rok), data_od=start, data_do=koniec)
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    # Bez kartoteki płac sprawozdanie bierze zatrudnienie z oświadczenia kierownika (art. 3 ust. 1 pkt 1a lit. c).
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        zatrudnienie=Decimal("3"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(rok + 1, 1, 20),
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    # Należność i zobowiązanie idą na podkonta kontrahentów, a kontrola zamknięcia porównuje saldo
    # konta z analityką z otwartymi rozrachunkami, więc zapisy na koncie syntetycznym by ją zerwały.
    konto_odbiorcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_ODBIORCY, obowiazuje_od=start
    )
    konto_dostawcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_DOSTAWCY, obowiazuje_od=start, konto_syntetyczne="210"
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        uchwala_data=date(rok - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("5000.00")),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("5000.00")),
        ],
    )

    def dekret(dzien: date, opis: str, pozycje: list[tuple[str, str, str]]) -> int:
        return uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=dzien,
            data_zaksiegowania=dzien,
            opis=opis,
            pozycje=[PozycjaDekretu(konto_numer=k, strona=s, kwota=Decimal(kw)) for k, s, kw in pozycje],
        )

    def zapis_na_koncie(dekret_id: int, konto: str) -> int:
        return int(
            conn.execute(
                "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
            ).fetchone()[0]
        )

    sprzedaz = dekret(
        date(rok, 3, 10), "Faktura sprzedaży 1",
        [(konto_odbiorcy, "Wn", "1230.00"), ("700", "Ma", "1000.00"), ("221", "Ma", "230.00")],
    )
    rozrachunek_sprzedazy = uslugi_ksiegi.otworz_rozrachunek(
        conn, kontekst=kontekst, zapis_id=zapis_na_koncie(sprzedaz, konto_odbiorcy), termin=date(rok, 4, 10)
    )
    zakup = dekret(
        date(rok, 4, 5), "Faktura zakupu — usługa obca",
        [("402", "Wn", "400.00"), ("222", "Wn", "92.00"), (konto_dostawcy, "Ma", "492.00")],
    )
    uslugi_ksiegi.otworz_rozrachunek(
        conn, kontekst=kontekst, zapis_id=zapis_na_koncie(zakup, konto_dostawcy), termin=date(rok, 5, 5)
    )
    wplata = dekret(
        date(rok, 5, 20), "Wpłata odbiorcy",
        [("130", "Wn", "1230.00"), (konto_odbiorcy, "Ma", "1230.00")],
    )
    uslugi_ksiegi.rozlicz_rozrachunek(
        conn, kontekst=kontekst, rozrachunek_id=rozrachunek_sprzedazy,
        zapis_id=zapis_na_koncie(wplata, konto_odbiorcy),
    )
