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
from eliczydlo.podatki import rejestr_regul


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


def rok_ujecia_faktury(conn: sqlite3.Connection, faktura_id: int) -> int | None:
    """Najpóźniejszy rok, w którym dokument albo jego ujęcie weszło do ksiąg, JPK, rejestru VAT
    albo zapłaty przy metodzie kasowej.

    Liczą się: wpisy KPiR faktury i jej korekt (korekta typu 2 księguje się w roku swojego
    wystawienia), wiersz rejestru VAT, zapłaty kasowe oraz faktury rozliczeniowe (ROZ), które
    rozliczyły zaliczkę. Gdy żadnego ujęcia nie ma, zwraca `None`: wtedy nie wiadomo, za który
    rok przechowywać dokument.
    """
    ids = [faktura_id]
    ids += [int(w[0]) for w in conn.execute("SELECT id FROM faktura_sprzedazy WHERE koryguje_fakture_id = ?", (faktura_id,))]
    ids += [int(w[0]) for w in conn.execute("SELECT rozliczenie_id FROM rozliczenie_zaliczki WHERE zaliczka_id = ?", (faktura_id,))]
    znaki = ",".join("?" * len(ids))
    lata = [int(w[0]) for w in conn.execute(
        f"SELECT rok FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id IN ({znaki})", ids)]
    lata += [int(str(w[0])[:4]) for w in conn.execute(
        f"SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id IN ({znaki})", ids)]
    lata += [int(str(w[0])[:4]) for w in conn.execute(
        f"SELECT data_zaplaty FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id IN ({znaki})", ids)]
    return max(lata, default=None)


def sprawdz_fakture_sprzedazy(conn: sqlite3.Connection, *, faktura_id: int, na_dzien: date) -> None:
    """Bramka usunięcia dokumentu własnej faktury sprzedaży.

    Szkic bez otwartej próby wysyłki nie wyszedł z programu, więc usuwa się go bez ograniczeń.
    Szkic z otwartą próbą mógł już dojść do KSeF (proces przerwany w trakcie żądania), więc bramka
    traktuje go jak wysłany. Rok przechowywania to najpóźniejszy rok ujęcia (`rok_ujecia_faktury`),
    a nie rok dnia przychodu z dat na fakturze: korekta, zaliczka i zapłata kasowa mogą wejść do
    ksiąg w innym roku.
    """
    wiersz = conn.execute("SELECT numer, status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None:
        return
    numer, status = wiersz
    otwarta = conn.execute(
        "SELECT 1 FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (faktura_id,)
    ).fetchone()
    if status == "robocza" and otwarta is None:
        return
    rok = rok_ujecia_faktury(conn, faktura_id)
    if rok is None:
        raise PodatkiError(
            f"Faktura {numer} nie ma żadnego ujęcia (KPiR, rejestr VAT, zapłata kasowa ani rozliczenie "
            "zaliczki), więc nie wiadomo, za który rok przechowywać dokument. Usunięcie odmawia.",
            kod="podatki.dokument_bez_ujecia",
        )
    sprawdz_usuniecie(rok_okresu=rok, na_dzien=na_dzien, opis=f"Faktura {numer}")
