"""Reguła kwot deklaracji OSS i IOSS: podatek w euro dla każdego państwa i stawki, korekty i kwota do zapłaty.

Sprzedaż przychodzi już zgrupowana po trójce (państwo, stawka, waluta). Złote przelicza się kursem EBC z ostatniego dnia
okresu, a zaokrągla raz na parę (państwo, stawka), po zsumowaniu złotych i euro (art. 130c ust. 4 pkt 2 i ust. 7 ustawy o VAT,
art. 138g ust. 4 pkt 2 i ust. 7).
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.faktury.dane_oss import WysylkaOss
from eliczydlo.moduly.vat.dane_oss_kwoty import DaneOss
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.podstawy import (
    OD,
    VAT_130C_4,
    VAT_130C_4A,
    VAT_130C_5A,
    VAT_130C_6,
    VAT_130C_7,
    VAT_130C_8,
    VAT_138G_4,
    VAT_138G_5,
    VAT_138G_6,
    VAT_138G_7,
    VAT_138G_8,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KLUCZ_KWOT = "vat.oss_kwoty"
KLUCZ_TERMINU_OSS = "vat.oss_deklaracja"
KLUCZ_TERMINU_IOSS = "vat.ioss_deklaracja"
KOD_BRAKU_KURSU = "vat.oss_brak_kursu"
KOD_INNE_PANSTWO = "vat.oss_inne_panstwo_wysylki"
KOD_BRAK_KRAJU_WYSYLKI = "vat.oss_brak_kraju_wysylki"
# Sprzedaż wysłana z innego państwa albo bez podanego kraju nie wchodzi do deklaracji OSS.
KODY_WYSYLKI: tuple[str, ...] = (KOD_INNE_PANSTWO, KOD_BRAK_KRAJU_WYSYLKI)
KODY_ODMOW: tuple[str, ...] = (KOD_BRAKU_KURSU, "vat.oss_waluta", *KODY_WYSYLKI)
_PANSTWO_IDENTYFIKACJI = "PL"

# Wynik terminu nazwany krótko, bo usługa czyta go po tej nazwie.
KLUCZ_WYNIKU_TERMINU = "termin"
_WALUTY = ("EUR", "PLN")


def _podstawy(procedura: Procedura) -> tuple[tuple[Podstawa, ...], ...]:
    """Kolejno: sumy, kurs, korekty, do zapłaty. OSS jest w art. 130c, IOSS w art. 138g."""
    if procedura is Procedura.OSS:
        return ((VAT_130C_4,), (VAT_130C_7,), (VAT_130C_5A,), (VAT_130C_6, VAT_130C_8))
    return ((VAT_138G_4,), (VAT_138G_7,), (VAT_138G_5,), (VAT_138G_6, VAT_138G_8))


def nieobjete_wysylki(wysylki: tuple[WysylkaOss, ...]) -> tuple[WysylkaOss, ...]:
    """Sprzedaż, której deklaracja OSS nie rozlicza: wysłana z innego państwa albo bez podanego kraju."""
    return tuple(w for w in wysylki if w.kraj_wysylki != _PANSTWO_IDENTYFIKACJI)


def _sprawdz_wysylki(wysylki: tuple[WysylkaOss, ...]) -> None:
    for numer, wysylka in enumerate(wysylki):
        pole = f"wysylki.{numer}.kraj_wysylki"
        if wysylka.kraj_wysylki is None:
            raise Odmowa(
                kod=KOD_BRAK_KRAJU_WYSYLKI,
                komunikat=f"Przy sprzedaży {wysylka.numer} nie wpisano kraju, z którego wysłano towar.",
                co_dalej="Wpisz kraj wysyłki przy tej sprzedaży.",
                pole=pole,
                przepisy=(VAT_130C_4A,),
            )
        if wysylka.kraj_wysylki != _PANSTWO_IDENTYFIKACJI:
            raise Odmowa(
                kod=KOD_INNE_PANSTWO,
                komunikat="Program nie rozlicza OSS przy wysyłce z innego państwa.",
                co_dalej="Przygotuj tę deklarację z księgowym.",
                pole=pole,
                przepisy=(VAT_130C_4A,),
            )


def oss_kwoty(r: Rachunek, d: DaneOss) -> Obliczenie:
    _sprawdz_wysylki(d.wysylki)
    okres = d.okres
    przepisy_sumy, przepisy_kursu, przepisy_korekty, przepisy_zaplaty = _podstawy(d.procedura)
    klucz_terminu = KLUCZ_TERMINU_OSS if d.procedura is Procedura.OSS else KLUCZ_TERMINU_IOSS
    r.termin(klucz_terminu, okres.do, jako=KLUCZ_WYNIKU_TERMINU)

    kurs = None if d.kurs is None else r.dana("kurs", "Kurs EBC, zł za euro", d.kurs, Jednostka.ZL_ZA_EUR)
    podstawy: dict[tuple[str, Decimal], list[Kwota]] = {}
    podatki: dict[tuple[str, Decimal], list[Kwota]] = {}
    for s in d.sprzedaz:
        if s.waluta not in _WALUTY:
            raise Odmowa(
                kod="vat.oss_waluta",
                komunikat="Program przelicza tu tylko złote i euro.",
                co_dalej="Przelicz kwotę na euro kursem EBC i wpisz ją w euro.",
                pole="waluta",
            )
        trojka = f"{s.panstwo}.{s.stawka}.{s.waluta}"
        opis = f"{s.panstwo}, stawka {s.stawka} %, {s.waluta}"
        if s.waluta == "PLN":
            if kurs is None:
                raise Odmowa(
                    kod=KOD_BRAKU_KURSU,
                    komunikat="Brakuje kursu euro na koniec tego okresu.",
                    co_dalej=f"Wpisz kurs Europejskiego Banku Centralnego z {okres.do:%d.%m.%Y}.",
                    pole="kurs",
                )
            podstawa = r.dana(f"podstawa.{trojka}", f"Podstawa {opis}", s.podstawa, Jednostka.ZL)
            podatek = r.dana(f"podatek.{trojka}", f"Podatek {opis}", s.podatek, Jednostka.ZL)
            # Przeliczenie idzie po sumie trójki, bo dwie sprzedaże po 95 zł dają 44,19 euro, a nie 2 × 22,09.
            podstawa = r.na_euro(f"eur.podstawa.{trojka}", f"Podstawa {opis} w euro", podstawa, kurs, przepisy_kursu)
            podatek = r.na_euro(f"eur.podatek.{trojka}", f"Podatek {opis} w euro", podatek, kurs, przepisy_kursu)
        else:
            podstawa = r.dana(f"podstawa.{trojka}", f"Podstawa {opis}", s.podstawa, Jednostka.EUR)
            podatek = r.dana(f"podatek.{trojka}", f"Podatek {opis}", s.podatek, Jednostka.EUR)
        grupa = (s.panstwo, s.stawka)
        podstawy.setdefault(grupa, []).append(podstawa)
        podatki.setdefault(grupa, []).append(podatek)

    podstawy_wierszy: list[Kwota] = []
    podatki_wierszy: list[Kwota] = []
    for grupa in sorted(podstawy):
        panstwo, stawka = grupa
        etykieta = f"{panstwo}.{stawka}"
        opis = f"{panstwo}, stawka {stawka} %"
        suma_podstawy = r.suma(
            f"grupa.podstawa.{etykieta}", f"Podstawa {opis}, w euro", *podstawy[grupa],
            przepisy=przepisy_sumy, jednostka=Jednostka.EUR,
        )
        suma_podatku = r.suma(
            f"grupa.podatek.{etykieta}", f"Podatek {opis}, w euro", *podatki[grupa],
            przepisy=przepisy_sumy, jednostka=Jednostka.EUR,
        )
        podstawy_wierszy.append(
            r.zaokraglij(f"wiersz.podstawa.{etykieta}", f"Podstawa {opis}", suma_podstawy,
                         Zaokraglenie.GROSZ_OD_POLOWY, przepisy_sumy)
        )
        podatki_wierszy.append(
            r.zaokraglij(f"wiersz.podatek.{etykieta}", f"Podatek {opis}", suma_podatku,
                         Zaokraglenie.GROSZ_OD_POLOWY, przepisy_sumy)
        )

    roznice: list[Kwota] = []
    for korekta in d.korekty:
        etykieta = f"{korekta.okres.od.isoformat()}.{korekta.panstwo}"
        opis = f"{korekta.panstwo}, okres od {korekta.okres.od:%d.%m.%Y}"
        teraz = r.dana(
            f"korekta.teraz.{etykieta}", f"Podatek teraz, {opis}", korekta.podatek_teraz, Jednostka.EUR
        )
        zlozony = r.dana(
            f"korekta.zlozony.{etykieta}", f"Podatek przy złożeniu, {opis}", korekta.podatek_zlozony, Jednostka.EUR
        )
        roznice.append(r.roznica(f"roznica.{etykieta}", f"Korekta, {opis}", teraz, zlozony, przepisy=przepisy_korekty))

    do_zaplaty = r.suma(
        "do_zaplaty", "Do zapłaty w euro", *podatki_wierszy, *roznice,
        przepisy=przepisy_zaplaty, jednostka=Jednostka.EUR,
    )
    return r.wynik(*podstawy_wierszy, *podatki_wierszy, *roznice, do_zaplaty)


WYBOR_OSS_KWOT: Wybor[DaneOss] = Wybor(
    klucz=KLUCZ_KWOT,
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=oss_kwoty, okno=Okno(OD, None)),),
)

WYBORY: tuple[Wybor[DaneOss], ...] = (WYBOR_OSS_KWOT,)
