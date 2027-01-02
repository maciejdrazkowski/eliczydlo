"""Reguły KRUS: kontynuacja ubezpieczenia rolniczego przy pozarolniczej działalności według art. 5a ustawy o KRUS."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.zus.dane_krus_iwa import DaneKrus
from eliczydlo.moduly.zus.podstawy import (
    KRUS_5A_1,
    KRUS_5A_1_PKT1,
    KRUS_5A_1_PKT2,
    KRUS_5A_1_PKT3,
    KRUS_5A_1_PKT4,
    KRUS_5A_1_PKT5,
    KRUS_5A_4,
    KRUS_5A_9,
    KRUS_5A_10,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu DU/1991/24, tekst jednolity DU/2025/1770.
OD_KRUS = date(2025, 11, 20)

KOD_KRUS_NIE_DLA_SPOLKI = "zus.krus_nie_dla_spolki"

POWOD_ZA_KROTKI_STAZ = "za_krotki_staz"
POWOD_BRAK_ROLNICTWA = "brak_rolnictwa"
POWOD_PRACOWNIK = "pracownik"
POWOD_EMERYTURA_LUB_RENTA = "emerytura_lub_renta"
POWOD_DZIALALNOSC_WYLACZONA = "dzialalnosc_wylaczona"
POWOD_BRAK_OSWIADCZENIA = "brak_oswiadczenia"
POWOD_OSWIADCZENIE_PO_TERMINIE = "oswiadczenie_po_terminie"
POWOD_PODATEK_PONAD_GRANICE = "podatek_ponad_granice"

# Tekst każdego powodu dla człowieka. Kod zostaje w wyniku, a tekst idzie do ekranu i wiersza poleceń.
OPIS_POWODU: dict[str, str] = {
    POWOD_ZA_KROTKI_STAZ: "Ubezpieczenie w pełnym zakresie trwało krócej niż 3 lata przed startem.",
    POWOD_BRAK_ROLNICTWA: "Nie prowadzi rolnictwa ponad 1 ha przeliczeniowy ani działu specjalnego.",
    POWOD_PRACOWNIK: "Jest pracownikiem albo pozostaje w stosunku służbowym.",
    POWOD_EMERYTURA_LUB_RENTA: "Ma ustalone prawo do emerytury, renty albo świadczeń z ubezpieczeń społecznych.",
    POWOD_DZIALALNOSC_WYLACZONA: "Działalność nie jest pozarolniczą działalnością gospodarczą w rozumieniu ustawy.",
    POWOD_BRAK_OSWIADCZENIA: "Nie ma oświadczenia o kontynuowaniu ubezpieczenia.",
    POWOD_OSWIADCZENIE_PO_TERMINIE: "Oświadczenie złożono po 14 dniach od startu.",
    POWOD_PODATEK_PONAD_GRANICE: "Podatek za poprzedni rok przekracza roczną kwotę graniczną.",
}

_PODSTAWY_STAZU: tuple[Podstawa, ...] = (KRUS_5A_1,)
_PODSTAWY_TRWANIA: tuple[Podstawa, ...] = (KRUS_5A_1,)
_CO_DALEJ_NIE_DOTYCZY = "Zgłoś się do ZUS."


def krus_kontynuacja(r: Rachunek, d: DaneKrus) -> Obliczenie:
    koniec_stazu = r.przesun(
        "koniec_stazu",
        "Dzień, w którym kończą się 3 lata ubezpieczenia",
        d.ubezpieczony_od,
        r.przepis("zus.krus_staz"),
        _PODSTAWY_STAZU,
    )
    staz_ok = r.porownaj_dni(
        "staz_ok", "Ubezpieczenie trwało 3 lata do startu", koniec_stazu, Relacja.NIE_WIEKSZE, d.start,
        _PODSTAWY_STAZU,
    )

    r.ustal(
        "rolnictwo", "Prowadzi rolnictwo albo dział specjalny", d.prowadzi_rolnictwo,
        "Odpowiedź firmy.", (KRUS_5A_1_PKT2,),
    )
    r.ustal("pracownik", "Jest pracownikiem", d.pracownik, "Odpowiedź firmy.", (KRUS_5A_1_PKT3,))
    r.ustal(
        "emerytura_lub_renta", "Ma emeryturę albo rentę", d.emerytura_lub_renta, "Odpowiedź firmy.",
        (KRUS_5A_1_PKT4,),
    )
    r.ustal(
        "dzialalnosc_wylaczona", "Działalność wyłączona z pozarolniczej", d.dzialalnosc_wylaczona,
        "Odpowiedź firmy.", (KRUS_5A_10,),
    )

    termin_oswiadczenia = r.termin("zus.termin_oswiadczenia_krus", d.start)
    oswiadczenie_ok = d.oswiadczenie is not None and d.oswiadczenie <= termin_oswiadczenia.dzien
    r.ustal(
        "oswiadczenie_w_terminie", "Oświadczenie złożone do terminu", oswiadczenie_ok,
        "Oświadczenie trzeba złożyć w ciągu 14 dni od startu.", (KRUS_5A_1_PKT1,),
    )

    if d.podatek_poprzedni is None:
        podatek_ok = True
        r.ustal(
            "podatek_ok", "Podatek w granicy kwoty granicznej", True,
            "W poprzednim roku nie prowadził działalności, więc granicy nie ma czego sprawdzać.",
            (KRUS_5A_1_PKT5,),
        )
    else:
        granica = r.przepis("zus.krus_kwota_graniczna", date(d.start.year - 1, 12, 31))
        podatek = r.dana("podatek_poprzedni", "Podatek za poprzedni rok", d.podatek_poprzedni, Jednostka.ZL)
        podatek_ok = r.porownaj(
            "podatek_ok", "Podatek nie przekracza kwoty granicznej", podatek, Relacja.NIE_WIEKSZE, granica,
            (KRUS_5A_1_PKT5, KRUS_5A_9),
        )

    powod = _pierwszy_powod(
        (
            (not staz_ok, POWOD_ZA_KROTKI_STAZ),
            (not d.prowadzi_rolnictwo, POWOD_BRAK_ROLNICTWA),
            (d.pracownik, POWOD_PRACOWNIK),
            (d.emerytura_lub_renta, POWOD_EMERYTURA_LUB_RENTA),
            (d.dzialalnosc_wylaczona, POWOD_DZIALALNOSC_WYLACZONA),
            (d.oswiadczenie is None, POWOD_BRAK_OSWIADCZENIA),
            (not oswiadczenie_ok, POWOD_OSWIADCZENIE_PO_TERMINIE),
            (not podatek_ok, POWOD_PODATEK_PONAD_GRANICE),
        )
    )
    r.ustal(
        "krus_trwa", "KRUS trwa", powod == "",
        "Ubezpieczenie trwa, gdy żaden warunek nie zawodzi.", _PODSTAWY_TRWANIA,
    )
    r.ustal("krus_powod", "Powód, dla którego KRUS nie trwa", powod, "Pusty, gdy KRUS trwa.", _PODSTAWY_TRWANIA)

    # Zaświadczenie składa się do 31 maja każdego roku. Po starcie, który wypada po tym dniu, liczy się kolejny rok.
    zaswiadczenie = r.termin("zus.termin_zaswiadczenia_krus", d.start)
    if zaswiadczenie.dzien < d.start:
        zaswiadczenie = r.termin(
            "zus.termin_zaswiadczenia_krus", date(d.start.year + 1, 1, 1), jako="termin_nastepny"
        )
    r.ustal(
        "zaswiadczenie_do", "Zaświadczenie albo oświadczenie do dnia", zaswiadczenie.dzien,
        "Najbliższy 31 maja nie wcześniejszy niż start.", (KRUS_5A_4,),
    )
    return r.wynik()


def _pierwszy_powod(warunki: tuple[tuple[bool, str], ...]) -> str:
    return next((powod for niespelniony, powod in warunki if niespelniony), "")


_KRUS_KRYTERIA_WIERSZ = Wiersz(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    regula=krus_kontynuacja,
    okno=Okno(OD_KRUS, None),
)

WYBOR_KRUS: Wybor[DaneKrus] = Wybor(
    klucz="zus.krus_kontynuacja",
    od=OD_KRUS,
    wiersze=(
        _KRUS_KRYTERIA_WIERSZ,
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod=KOD_KRUS_NIE_DLA_SPOLKI,
            komunikat="Kontynuacja KRUS nie dotyczy wspólnika spółki handlowej.",
            co_dalej=_CO_DALEJ_NIE_DOTYCZY,
            okno=Okno(OD_KRUS, None),
            przepisy=(KRUS_5A_10,),
        ),
    ),
)
