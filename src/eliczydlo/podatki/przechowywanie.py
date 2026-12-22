"""Przechowywanie dokumentów do upływu przedawnienia (art. 86 § 1 OP).

Faktura, która weszła do ksiąg albo do złożonego JPK, jest dowodem zobowiązania podatkowego.
Nie wolno jej usunąć z bazy przed upływem przedawnienia tego zobowiązania (art. 70 § 1 OP:
5 lat od końca roku, w którym upłynął termin płatności). Liczbę lat trzyma rejestr reguł
(`PRZEDAWNIENIE_ZOBOWIAZANIA_LAT`), a ten moduł tylko układa datę i decyduje o odmowie.

Program nie zna zdarzeń, które wydłużają bieg przedawnienia (art. 70 § 2 OP: decyzje z art. 67a,
przedłużenie terminu płatności). Wyliczona data jest więc najwcześniejszą możliwą.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import momenty, rejestr_regul


def wolno_usunac_od(rok_okresu: int, na_dzien: date) -> date:
    """Pierwszy dzień, od którego wolno usunąć dokument z ksiąg za `rok_okresu`.

    Dokument z ksiąg służy też rocznemu zobowiązaniu (PIT albo CIT za ten rok), którego termin
    płatności przypada w roku następnym. Ta data przechowywania jest dłuższa niż przy miesięcznym
    VAT, więc to ona wyznacza koniec przechowywania. Brak reguły na `na_dzien` to odmowa wyjątkiem
    z rejestru, nie domyślne 5 lat.
    """
    lata = int(rejestr_regul.wartosc(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, na_dzien))
    rok_platnosci = rok_okresu + 1
    return date(rok_platnosci + lata + 1, 1, 1)


def sprawdz_usuniecie(*, rok_okresu: int, na_dzien: date, opis: str) -> None:
    """Odmawia usunięcia dokumentu, który wszedł do ksiąg albo JPK, dopóki zobowiązanie
    za `rok_okresu` nie jest przedawnione. Odmowa podaje przepis i datę, od której wolno."""
    wolno_od = wolno_usunac_od(rok_okresu, na_dzien)
    if na_dzien >= wolno_od:
        return
    raise PodatkiError(
        f"{opis}: wszedł do ksiąg albo złożonego JPK za rok {rok_okresu}, a zobowiązanie "
        "jeszcze się nie przedawniło. Dokumenty ksiąg przechowuje się do upływu przedawnienia "
        "(art. 86 § 1 i art. 70 § 1 Ordynacji podatkowej). "
        f"Usunięcie wolno najwcześniej od {wolno_od:%d.%m.%Y}. To najwcześniejszy termin: program nie "
        "uwzględnia zawieszenia ani przerwania biegu (art. 70 § 3-6 OP), przedawnienia ryczałtu od dochodów "
        "spółek (art. 70 § 1a OP), przechowywania dokumentów spółki (art. 74 ust. 2 pkt 4 UoR) ani 10-letniej "
        "ewidencji OSS (art. 130d ust. 3 ustawy o VAT). Przy nich termin może być późniejszy.",
        kod="podatki.dokument_nieprzedawniony",
    )


def sprawdz_fakture_sprzedazy(conn: sqlite3.Connection, *, faktura_id: int, na_dzien: date) -> None:
    """Bramka usunięcia dokumentu własnej faktury sprzedaży.

    Robocza faktura nie ma numeru KSeF ani wysyłki, więc nie weszła do ksiąg ani JPK i usuwa się ją
    bez ograniczeń. Każdy inny status oznacza wystawienie: faktura ma numer i jest w rejestrze
    sprzedaży, z którego JPK bierze wiersze. Rok okresu to rok dnia przychodu faktury, tak jak
    w KPiR, bo to on wyznacza, do której ewidencji i rocznego rozliczenia faktura należy.
    """
    wiersz = conn.execute(
        "SELECT numer, status, data_sprzedazy, data_wystawienia, usluga_okresowa FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None or wiersz[1] == "robocza":
        return
    numer, _status, data_sprzedazy, data_wystawienia, okresowa = wiersz
    if data_wystawienia is None:
        raise PodatkiError(
            f"Faktura {numer} nie ma daty wystawienia, więc nie da się ustalić roku okresu i "
            "termin przechowywania nie jest znany. Usunięcie odmawia.",
            kod="podatki.dokument_bez_daty",
        )
    dzien = momenty.dzien_przychodu_faktury(
        date.fromisoformat(data_sprzedazy) if data_sprzedazy else None,
        date.fromisoformat(data_wystawienia),
        okresowa=bool(okresowa),
    )
    sprawdz_usuniecie(rok_okresu=dzien.year, na_dzien=na_dzien, opis=f"Faktura {numer}")
