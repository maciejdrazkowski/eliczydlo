"""Sklejka pobrania kursu NBP ze śladem w dzienniku (`uslugi/kursy.py`).

Pobranie kursu to polecenie użytkownika (CLI `kurs nbp`, przycisk w
formularzu importu usług, zadanie kolejki ze strony) i NICZEGO nie
zapisuje do dokumentów: wynik `kursy.nbp.WynikKursu` jest propozycją do
zatwierdzenia. Ślad w dzienniku zdarzeń (operacja `kurs_nbp_pobrano`)
dokumentuje, CO zaproponowano i KIEDY — to jedyne powiązanie między
późniejszym kursem przepisanym do faktury a źródłem, z którego go
przepisano. Kurs niezaakceptowany nie zostawia po sobie niczego poza tym
wpisem.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import httpx

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kursy import nbp
from eliczydlo.uslugi.wejscie import operacja


def pobierz_kurs_nbp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    waluta: str,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> nbp.WynikKursu:
    """Kurs średni NBP tabeli A z ostatniego dnia roboczego poprzedzającego
    `na_dzien` (bez podania — dziś; mówią o tym help CLI `kurs nbp` i
    komunikat wyniku), z numerem tabeli i datą publikacji —
    PROPOZYCJA do zatwierdzenia, nigdy zapis do dokumentu. Błąd sieci albo
    brak tabeli wraca w `wynik.blad`, nie wyjątkiem (jak
    `kontrahenci.bialalista`)."""
    # `cfg` jest tu dla jednolitej sygnatury usług (jak w
    # `uslugi.kontrahenci.sprawdz_i_zapisz_cache`, która też go nie czyta):
    # sieć do NBP nie potrzebuje configu, baza służy dziennikowi.
    with operacja(conn, kontekst), transakcja(conn):
        dzien = na_dzien or date.today()
        wynik = nbp.pobierz(waluta, dzien, client=client)
        if wynik.blad is None:
            assert wynik.tabela is not None
            assert wynik.data_publikacji is not None
            assert wynik.kurs is not None
            dziennik.zapisz(
                conn,
                operacja="kurs_nbp_pobrano",
                encja="kurs_nbp",
                dane_po={
                    "waluta": wynik.waluta,
                    "na_dzien": wynik.na_dzien.isoformat(),
                    "tabela": wynik.tabela,
                    "data_publikacji": wynik.data_publikacji.isoformat(),
                    "kurs": str(wynik.kurs),
                    "uwaga": "propozycja do zatwierdzenia; sam nie wchodzi do dokumentów",
                },
            )
        return wynik


_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class WynikUzupelnieniaKursu:
    faktura_zakupu_id: int
    numer_faktury: str
    waluta: str
    kurs: Decimal
    tabela: str
    netto_pln: Decimal
    #: `nbp` gdy kurs pobrano z API NBP na to polecenie, `reczny` gdy człowiek przepisał kurs.
    zrodlo: str
    #: Dzień publikacji tabeli. `None` przy wpisie ręcznym, bo wtedy program go nie zna.
    data_publikacji: date | None


def uzupelnij_kurs_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    kurs: Decimal | None = None,
    tabela: str | None = None,
    z_nbp: bool = False,
    client: httpx.Client | None = None,
) -> WynikUzupelnieniaKursu:
    """Uzupełnia kurs NBP faktury zakupu w walucie obcej, którego nie zdążył pobrać odbiór
    z KSeF (NBP nie odpowiedział). Dokładnie jeden tryb: `z_nbp` pobiera kurs z dnia roboczego
    przed wystawieniem (art. 11a ust. 2 PIT, ten sam dzień co przy odbiorze), a `kurs` z `tabela`
    to wpis człowieka z tab NBP. Brak kursu albo błąd sieci to odmowa bez zapisu. Netto w złotych
    liczy się tak samo jak przy odbiorze, więc KPiR dostaje tę samą kwotę."""
    if z_nbp == (kurs is not None or tabela is not None):
        raise NieprawidloweDaneError(
            "Podaj albo --z-nbp, albo kurs i tabelę z tab NBP, dokładnie jedno z dwóch.",
            kod="kurs.tryb",
        )
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT numer_faktury, waluta, netto, data_wystawienia, kurs_nbp "
            "FROM faktura_zakupu WHERE id = ?",
            (faktura_id,),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury zakupu o id={faktura_id}.", kod="kurs.brak_faktury")
    if wiersz["waluta"] == "PLN":
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} jest w złotych, kurs jej nie dotyczy.",
            kod="kurs.faktura_pln",
        )
    if wiersz["kurs_nbp"] is not None:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz['numer_faktury']} ma już kurs NBP; program nie nadpisuje zapisanego kursu.",
            kod="kurs.juz_jest",
        )

    # Pobranie z sieci przed transakcją: blokada zapisu nie czeka na NBP.
    with operacja(conn, kontekst):
        if z_nbp:
            wynik = nbp.pobierz(wiersz["waluta"], date.fromisoformat(wiersz["data_wystawienia"]), client=client)
            if wynik.blad is not None or wynik.kurs is None or wynik.tabela is None or wynik.data_publikacji is None:
                raise NieprawidloweDaneError(
                    f"NIE POBRANO kursu {wiersz['waluta']} z NBP: {wynik.blad}. Nic nie zapisano; "
                    "ponów albo wpisz kurs i tabelę z tab NBP.",
                    kod="kurs.nbp_niedostepny",
                )
            kurs_wartosc, tabela_wartosc = wynik.kurs, wynik.tabela
            zrodlo, publikacja = "nbp", wynik.data_publikacji
        else:
            if kurs is None or kurs <= 0:
                raise NieprawidloweDaneError("Kurs musi być dodatni.", kod="kurs.zle_dane")
            if tabela is None or not tabela.strip():
                raise NieprawidloweDaneError(
                    "Podaj numer tabeli NBP, np. 173/A/NBP/2026.", kod="kurs.zle_dane"
                )
            kurs_wartosc, tabela_wartosc = kurs, tabela.strip()
            zrodlo, publikacja = "reczny", None

        netto_pln = (Decimal(wiersz["netto"]) * kurs_wartosc).quantize(_GROSZ, rounding=ROUND_HALF_UP)
        kurs_tekst = str(kurs_wartosc).replace(".", ",")
        with transakcja(conn):
            conn.execute(
                "UPDATE faktura_zakupu SET kurs_nbp = ?, tabela_nbp = ?, netto_pln = ? "
                "WHERE id = ? AND kurs_nbp IS NULL",
                (kurs_tekst, tabela_wartosc, str(netto_pln), faktura_id),
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_zakupu_kurs_uzupelniony",
                encja="faktura_zakupu",
                encja_id=faktura_id,
                dane_po={
                    "kurs_nbp": kurs_tekst,
                    "tabela_nbp": tabela_wartosc,
                    "netto_pln": str(netto_pln),
                    "zrodlo": zrodlo,
                    "data_publikacji": publikacja.isoformat() if publikacja else None,
                },
            )

    return WynikUzupelnieniaKursu(
        faktura_zakupu_id=faktura_id,
        numer_faktury=wiersz["numer_faktury"],
        waluta=wiersz["waluta"],
        kurs=kurs_wartosc,
        tabela=tabela_wartosc,
        netto_pln=netto_pln,
        zrodlo=zrodlo,
        data_publikacji=publikacja,
    )
