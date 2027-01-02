"""Reguły kary za fakturę poza KSeF (art. 106ni ust. 1) i dodatkowego zobowiązania nabywcy (art. 109a)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_skutki import DaneKary, DaneSankcji, Naruszenie
from eliczydlo.moduly.faktury.podstawy import NOWELA_1745_2_1, VAT_106NG, VAT_106NI_1, VAT_106NI_4, VAT_109A
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Wyłączenie postępowania karnego z art. 106ni ust. 4 działa od 1.02.2026, bo jego zakresu nie przesunięto.
# Wcześniej nie było obowiązku KSeF, którego naruszenie mogłoby być karane.
OD = date(2026, 2, 1)
# Dodatkowe zobowiązanie z art. 109a obowiązuje od 1.01.2020, więc tabela zaczyna się przed obowiązkiem KSeF.
OD_SANKCJI = date(2020, 1, 1)

_SPOSOBY_OFFLINE: tuple[SposobWystawienia, ...] = (
    SposobWystawienia.OFFLINE24,
    SposobWystawienia.NIEDOSTEPNOSC,
    SposobWystawienia.AWARIA,
)


def _para_zgodna(naruszenie: Naruszenie, sposob: SposobWystawienia) -> bool:
    # Awaria całkowita pasuje do każdego naruszenia, bo wtedy wolno wystawić papier i nie trzeba nic dosyłać.
    if sposob is SposobWystawienia.AWARIA_CALKOWITA:
        return True
    match naruszenie:
        case Naruszenie.NIE_WYSTAWIONO_W_KSEF:
            return sposob is SposobWystawienia.POZA_KSEF
        case Naruszenie.NIE_PRZESLANO_W_TERMINIE | Naruszenie.NIEZGODNIE_ZE_WZOREM:
            return sposob in _SPOSOBY_OFFLINE
        case _:
            assert_never(naruszenie)


def kara_ksef(r: Rachunek, d: DaneKary) -> Obliczenie:
    if not _para_zgodna(d.naruszenie, d.sposob):
        raise Odmowa(
            "faktury.naruszenie_niezgodne",
            "To naruszenie nie pasuje do sposobu wystawienia faktury.",
            "Popraw naruszenie albo sposób wystawienia.",
            pole="sposob",
            przepisy=(VAT_106NI_1,),
        )
    if d.podatek < 0:
        raise Odmowa(
            "faktury.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Podaj kwoty z faktury pierwotnej.",
            pole="podatek",
            przepisy=(VAT_106NI_1,),
        )
    if d.naleznosc < 0:
        raise Odmowa(
            "faktury.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Podaj kwoty z faktury pierwotnej.",
            pole="naleznosc",
            przepisy=(VAT_106NI_1,),
        )
    # Ustęp 4 działa tylko przy niedopełnieniu obowiązku, który wymienia. Wzoru faktury nie wymienia, a przy awarii
    # całkowitej nie ma ani obowiązku wystawienia w KSeF, ani obowiązku dosłania.
    podstawy_karne: tuple[Podstawa, ...] = (VAT_106NI_4,)
    if d.sposob is SposobWystawienia.AWARIA_CALKOWITA:
        bez_karnego = False
        opis = "Przy awarii całkowitej nie ma obowiązku, o którym mówi ustęp 4, więc ten przepis nie ma zastosowania."
        podstawy_karne = (VAT_106NI_4, VAT_106NG)
    elif d.naruszenie is Naruszenie.NIEZGODNIE_ZE_WZOREM:
        bez_karnego = False
        opis = "Ten obowiązek nie jest wymieniony w ustępie 4, więc wyłączenie z tego przepisu nie działa."
    else:
        bez_karnego = True
        opis = "Nie wszczyna się postępowania w sprawach o przestępstwa i wykroczenia skarbowe."
    r.ustal("bez_postepowania_karnego", "Bez postępowania karnego", bez_karnego, opis, podstawy_karne)
    if not r.obowiazuje("faktury.kary_ksef"):
        return r.wynik(
            r.zero("gorna_granica", "Najwyższa możliwa kara", "kary działają od 1.01.2028", (VAT_106NI_1,))
        )
    # Przy awarii całkowitej nie trzeba dosyłać faktury, więc kary nie ma przy żadnym naruszeniu. Nowelizacja
    # wykreśliła z art. 106ni ust. 1 pkt 2 awarię całkowitą, więc niezgodność ze wzorem w tej awarii nie jest karana.
    if d.sposob is SposobWystawienia.AWARIA_CALKOWITA:
        return r.wynik(
            r.zero(
                "gorna_granica",
                "Najwyższa możliwa kara",
                "przy awarii całkowitej nie trzeba dosyłać faktury",
                (NOWELA_1745_2_1, VAT_106NG),
            )
        )
    podatek = r.dana("podatek", "Kwota podatku na fakturze", d.podatek, Jednostka.ZL)
    naleznosc = r.dana("naleznosc", "Należność ogółem na fakturze", d.naleznosc, Jednostka.ZL)
    zero_zl = r.dana("brak_podatku", "Brak podatku", Decimal(0), Jednostka.ZL)
    # Bez podatku górna granica liczy się od należności, bo ustawa wtedy podaje procent należności.
    if r.porownaj(
        "bez_podatku", "Faktura nie wykazuje podatku", podatek, Relacja.ROWNE, zero_zl, (VAT_106NI_1,)
    ):
        granica = r.iloczyn(
            "gorna_granica",
            "Najwyższa możliwa kara",
            naleznosc,
            r.przepis("faktury.kara_od_naleznosci"),
            przepisy=(VAT_106NI_1,),
        )
    else:
        granica = r.iloczyn(
            "gorna_granica",
            "Najwyższa możliwa kara",
            podatek,
            r.przepis("faktury.kara_od_podatku"),
            przepisy=(VAT_106NI_1,),
        )
    if d.doreczono_decyzje is not None:
        r.termin("faktury.zaplata_kary", d.doreczono_decyzje)
    return r.wynik(granica)


def sankcja_nabywcy(r: Rachunek, d: DaneSankcji) -> Obliczenie:
    # Spółka nie jest osobą fizyczną, więc odpowiedzialność karna za czyn nie może jej wyłączać dodatkowego zobowiązania.
    if d.odpowiada_karnie and r.cechy.forma is not Forma.JDG:
        raise Odmowa(
            "faktury.nie_osoba_fizyczna",
            "Spółka nie jest osobą fizyczną.",
            "Odznacz to pole.",
            pole="odpowiada_karnie",
            przepisy=(VAT_109A,),
        )
    if d.podatek < 0:
        raise Odmowa(
            "faktury.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Podaj kwoty z faktury pierwotnej.",
            pole="podatek",
            przepisy=(VAT_109A,),
        )
    podatek = r.dana("podatek", "Podatek wykazany na fakturze", d.podatek, Jednostka.ZL)
    if not d.naruszenie or d.odpowiada_karnie:
        return r.wynik(
            r.zero(
                "dodatkowe_zobowiazanie",
                "Dodatkowe zobowiązanie podatkowe",
                "brak naruszenia albo odpowiedzialność karna za ten sam czyn",
                (VAT_109A,),
            )
        )
    surowe = r.iloczyn(
        "dodatkowe_surowe",
        "Dodatkowe zobowiązanie przed zaokrągleniem",
        podatek,
        r.przepis("faktury.dodatkowe_zobowiazanie_nabywcy"),
        przepisy=(VAT_109A,),
    )
    # Kwotę ustala organ w decyzji, więc zaokrąglenie do grosza jest szacunkiem programu.
    return r.wynik(
        r.zaokraglij(
            "dodatkowe_zobowiazanie",
            "Dodatkowe zobowiązanie podatkowe",
            surowe,
            Zaokraglenie.GROSZ_OD_POLOWY,
            (VAT_109A,),
        )
    )


KARA_KSEF = Wybor(
    klucz="faktury.kara_ksef",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=kara_ksef, okno=Okno(OD, None)),),
)

# Zwolniony z VAT nie prowadzi ewidencji, więc dla niego tabela odmawia, a nie liczy zero.
SANKCJA_NABYCA = Wybor(
    klucz="faktury.sankcja_nabywcy",
    od=OD_SANKCJI,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=sankcja_nabywcy, okno=Okno(OD_SANKCJI, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="faktury.bez_ewidencji_vat",
            komunikat="Podatnik zwolniony z VAT nie prowadzi ewidencji, której dotyczy ta sankcja.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD_SANKCJI, None),
        ),
    ),
)
