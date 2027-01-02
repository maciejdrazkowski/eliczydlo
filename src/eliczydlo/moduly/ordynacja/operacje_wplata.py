"""Operacje wpłaty na mikrorachunek: karta z numerem i kodem QR oraz zapis odpowiedzi wspólnika o VAT."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_wplata
from eliczydlo.moduly.ordynacja.dane_wplata import KartaWplaty, PokazWplate, TytulWplaty, ZapiszWspolnikVat
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_TYTULU = (
    (TytulWplaty.PIT_ZALICZKA_SKALA, "Zaliczka PIT na skali"),
    (TytulWplaty.PIT_ZALICZKA_LINIOWY, "Zaliczka PIT liniowa (PPL)"),
    (TytulWplaty.PIT_36, "PIT-36 z zeznania"),
    (TytulWplaty.PIT_36L, "PIT-36L z zeznania"),
    (TytulWplaty.DANINA, "Danina solidarnościowa"),
    (TytulWplaty.CIT_ZALICZKA, "Zaliczka CIT"),
    (TytulWplaty.CIT_8, "CIT-8 z zeznania"),
    (TytulWplaty.RYCZALT, "Ryczałt od przychodów ewidencjonowanych"),
    (TytulWplaty.PIT_28, "PIT-28 z zeznania"),
    (TytulWplaty.JPK_V7M, "VAT z deklaracji JPK_V7M"),
    (TytulWplaty.JPK_V7K, "VAT z deklaracji JPK_V7K"),
)

_POLA_WPLATY = (
    PoleWejscia(nazwa="tytul", etykieta="Podatek albo danina", nazwy=_NAZWY_TYTULU),
    PoleWejscia(nazwa="okres", etykieta="Okres wpłaty", podpowiedz="Miesiąc, kwartał albo rok"),
    PoleWejscia(
        nazwa="zaplata",
        etykieta="Dzień zapłaty",
        podpowiedz="Dzień, w którym pieniądze mają wyjść z konta",
    ),
    PoleWejscia(
        nazwa="kwota",
        etykieta="Kwota wpłaty, w złotych z groszami",
        podpowiedz="Zero albo 10 000 zł i więcej pokazuje kartę bez kodu QR",
    ),
    PoleWejscia(
        nazwa="wspolnik_id",
        etykieta="Wspólnik, który płaci",
        podpowiedz="Puste dla firmy",
        nieobowiazkowe=True,
    ),
)

_POLA_ZAPISU_WSPOLNIKA = (
    PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik"),
    PoleWejscia(nazwa="od", etykieta="Odpowiedź obowiązuje od", podpowiedz="Dzień, od którego odpowiedź się liczy"),
    PoleWejscia(nazwa="tak", etykieta="Wspólnik jest zarejestrowany w VAT"),
)


def _grupami(numer: str) -> str:
    return " ".join(numer[i : i + 4] for i in range(0, len(numer), 4))


def _zdanie_karty(karta: KartaWplaty) -> str:
    w = karta.wplata
    if karta.obraz_qr is not None:
        qr = "Kod QR z kwotą jest gotowy."
    elif karta.kwota <= 0:
        qr = "Kodu QR nie ma, bo kwota jest zerem."
    else:
        qr = "Kodu QR nie ma, bo format kodu mieści kwoty do 9999,99 zł."
    return (
        f"Rachunek {_grupami(w.numer)}, symbol {w.symbol}, okres {w.okres}, "
        f"identyfikator {w.typ_identyfikatora} {w.identyfikator}, tytuł „{w.tytul}”. {qr}"
    )


def _zdanie_zapisu(_: int) -> str:
    return "Odpowiedź wspólnika zapisana. Obowiązuje od wskazanego dnia."


def _dzien_wplaty(p: PokazWplate) -> date:
    return p.zaplata


def _dzien_zapisu(p: ZapiszWspolnikVat) -> date:
    return p.od


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaWplaty = Operacja[PokazWplate, KartaWplaty, Never, Never]
type OperacjaZapisuWspolnika = Operacja[ZapiszWspolnikVat, int, Never, Never]

OPERACJE_WPLATA: tuple[OperacjaWplaty | OperacjaZapisuWspolnika, ...] = (
    Operacja(
        klucz="ordynacja.wplata_dane",
        nazwa="Dane wpłaty na mikrorachunek",
        opis=(
            "Pokazuje numer mikrorachunku, symbol, okres i tytuł przelewu dla podatku. "
            "Przy kwocie od zera do 9999,99 zł daje też kod QR. Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PokazWplate,
        wykonaj=usluga_wplata.karta_wplaty,
        pola=_POLA_WPLATY,
        wynik=WynikKarta(zdanie=_zdanie_karty),
        dzien=_dzien_wplaty,
    ),
    Operacja(
        klucz="ordynacja.wspolnik_vat_zapisz",
        nazwa="Rejestracja VAT wspólnika",
        opis="Zapisuje, czy wspólnik jest sam zarejestrowany w VAT. Od tej odpowiedzi zależy numer mikrorachunku.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWspolnikVat,
        wykonaj=usluga_wplata.zapisz_wspolnik_vat,
        pola=_POLA_ZAPISU_WSPOLNIKA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Odpowiedź wspólnika zapisz jeszcze raz z inną wartością.",
        dzien=_dzien_zapisu,
    ),
)
