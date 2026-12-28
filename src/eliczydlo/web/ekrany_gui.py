"""Tabela: wszystkie ekrany okna, kreator, dialogi i akcje menu z
etapem, w którym mają pojawić się na stronie.

To JEDYNE źródło etykiet, grup, kolejności i toru pozycji menu strony:
moduł ekranu (`web/trasy/<klucz>.py`) deklaruje tylko `Ekran(klucz=…,
sciezka=…)`, a menu składa się stąd (`web.ekrany.menu_dla`). Dzięki temu
dodanie ekranu nie dotyka tego pliku i nie ma
jak rozjechać etykiety z oknem: zgodność tabeli z `gui/okno_glowne.py`
i z plikami `gui/screens/` sprawdza `tests/web/test_web_ekrany_tabela.py`.

Kolejność `EKRANY` to kolejność nawigacji okna (grupa po grupie, liść po
liściu). `tor` rozstrzyga WYŁĄCZNIE `web.ekrany.dostepny` przez
`uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)` (reguły 6 i 13) —
napisy poniżej nie są porównywane z `cfg.rodzaj_ksiegi`.

`etap` = etap wdrożenia, w którym ekran POJAWIA SIĘ na stronie ("1e", "2" …
"5"). Ekrany z listą w 1e (`faktury_*`) dostają akcje w etapie — to
rozstrzygają mapy (`tests/web/mapa_pokrycia.py`), nie ta tabela.
"""

from __future__ import annotations

from dataclasses import dataclass

TOR_OBA = "oba"
TOR_KPIR = "kpir"
TOR_KSIEGI_HANDLOWE = "ksiegi_handlowe"
#: Ekran PIT-u osoby fizycznej: tylko JDG. Spółka cywilna prowadzi KPiR, ale PIT płacą wspólnicy.
TOR_JDG = "jdg"
#: Ekran wspólników: tylko spółka cywilna.
TOR_SPOLKA_CYWILNA = "sp_cywilna"

# "w3": bramka TESTOWA e-Deklaracji na
#: karcie Podatki (wysyłka, status, UPO). Etap otwarty: nie jest w
#: ETAPY_ZAMKNIETE, bo jeszcze nie jest domknięty.
# "5b": okno i strona Lista płac (utworzenie, pozycje, wydruk, zatwierdzenie,
#: księgowanie). Zamknięty w tym samym etapie co ekran.
# "5c": panel „DRA i RCA płatnika” na Podatkach (JDG) i na ekranie Płace > DRA i RCA płatnika (oba tory): plik KEDU z osobami,
#: odnotowanie, wpłata składek (`place wplata`), nkup spółki i kod QR składek.
#: Testy w `test_gui_dra_rca_platnika.py` i `web/test_web_dra_rca_platnika.py`.
# "5d": PIT-4R i PIT-11 (E5d): okno i strona, testy w `test_gui_deklaracje_place.py`
#: i `web/test_web_deklaracje_place.py`.
# "2b": usuwanie wpisu obniżenia z art. 108d na oknie i stronie (kontynuacja etapu 2). Adapter i CLI są, ekranu
#: jeszcze nie ma, więc etap jest otwarty.
ETAPY = ("1e", "2", "2b", "3", "4", "5", "5b", "5c", "5d", "5e", "w3")

#: Etapy, w których WSZYSTKIE elementy tabeli mają już odpowiednik na
# stronie; test egzekwuje to dla każdego etapu z tego zbioru (ekran
#: zarejestrowany, a kreator/dialogi/akcje wymienione w `Ekran.pokrywa`).
#: Ekran odkomentowuje WYŁĄCZNIE swój wiersz, gdy jego kontrakt jest
#: zielony — wiersze są rozdzielone, żeby równoległe zmiany nie
#: konfliktowały przy scalaniu.
ETAPY_ZAMKNIETE: set[str] = set()
# --- e (szkielet + ekrany tylko do odczytu): zamknięta ---
ETAPY_ZAMKNIETE.add("1e")
# --- (KSeF i faktury): zamknięta ---
ETAPY_ZAMKNIETE.add("2")
# --- (rozliczenie miesiąca i podatki miesięczne) ---
ETAPY_ZAMKNIETE.add("3")
# --- (zamknięcia, rok, środki trwałe, VAT/JPK) ---
ETAPY_ZAMKNIETE.add("4")
# --- (kartoteki, księgi handlowe, centrum) ---
ETAPY_ZAMKNIETE.add("5")
# --- (lista płac: okno i strona) ---
ETAPY_ZAMKNIETE.add("5b")
# --- (PIT-4R i PIT-11 płatnika: okno i strona) ---
ETAPY_ZAMKNIETE.add("5d")
# --- (DRA i RCA płatnika na Podatkach: okno i strona) ---
ETAPY_ZAMKNIETE.add("5c")


@dataclass(frozen=True)
class EkranGui:
    #: Nazwa pliku `gui/screens/<klucz>.py` — ten sam napis jest nazwą
    #: modułu `web/trasy/<klucz>.py` i kluczem `Ekran.klucz`.
    klucz: str
    #: Klucz pozycji w `okno_glowne._GRUPY` (bywa inny niż nazwa pliku).
    klucz_nawigacji: str
    etykieta: str
    #: Etykieta grupy nawigacji; pusty napis = pozycja najwyższego poziomu.
    grupa: str
    tor: str
    etap: str
    uwagi: str = ""

    @property
    def plik(self) -> str:
        return f"gui/screens/{self.klucz}.py"


@dataclass(frozen=True)
class ElementGui:
    """Element okna bez własnej pozycji menu: kreator, plik dialogów,
    sekcja innego ekranu, akcja menu albo element powłoki. Odpowiednik na stronie wskazuje
    `Ekran.pokrywa` któregoś zarejestrowanego ekranu."""

    klucz: str
    rodzaj: str
    plik: str
    opis: str
    etap: str


EKRANY: tuple[EkranGui, ...] = (
    EkranGui("pulpit", "pulpit", "Pulpit", "", TOR_OBA, "1e"),
    EkranGui("skrzynka", "skrzynka", "Skrzynka pracy", "", TOR_OBA, "1e"),
    EkranGui("dokumenty", "dokumenty", "Dokumenty miesiąca", "Dokumenty", TOR_OBA, "2"),
    EkranGui("faktury_sprzedaz", "faktury_sprzedaz", "Faktury sprzedaży", "Dokumenty", TOR_OBA, "1e",
             "lista w 1e; wystawianie, księgowanie i próby KSeF w etapie 2"),
    EkranGui("faktury_zakup", "faktury_zakup", "Faktury zakupu", "Dokumenty", TOR_OBA, "1e",
             "lista w 1e; pobranie z KSeF i księgowanie w etapie 2"),
    EkranGui("faktury_zaliczkowe", "faktury_zaliczkowe", "Faktura zaliczkowa i rozliczeniowa", "Dokumenty", TOR_OBA, "2",
             "ZAL i ROZ dla KPiR i spółki (dekret zaliczek w księgach spółki)"),
    EkranGui("faktury_korekty", "faktury_korekty", "Korekta faktury", "Dokumenty", TOR_OBA, "2",
             "korekta FV, ZAL i ROZ dla KPiR i spółki (storno i nowy dekret w księgach spółki)"),
    EkranGui("bank", "bank", "Bank", "", TOR_OBA, "3"),
    EkranGui("prognoza_gotowki", "prognoza_gotowki", "Prognoza gotówki", "", TOR_OBA, "3"),
    EkranGui("kontrola_miesiaca", "kontrola", "Kontrola", "Rozliczenie miesiąca", TOR_OBA, "3"),
    EkranGui("wyliczenia_miesiaca", "wyliczenia", "Wyliczenia", "Rozliczenie miesiąca", TOR_OBA, "3"),
    EkranGui("wysylki_miesiaca", "wysylki", "Wysyłki", "Rozliczenie miesiąca", TOR_OBA, "3"),
    EkranGui("platnosci_miesiaca", "platnosci", "Płatności", "Rozliczenie miesiąca", TOR_OBA, "3"),
    EkranGui("podsumowanie_miesiaca", "podsumowanie_miesiaca", "Podsumowanie", "Rozliczenie miesiąca", TOR_JDG, "3"),
    EkranGui("zamkniecie_krok7", "zamkniecie_krok7", "Zamknięcie", "Rozliczenie miesiąca", TOR_OBA, "3"),
    EkranGui("ksiega", "ksiega", "KPiR", "Księgowość", TOR_KPIR, "1e"),
    EkranGui("srodki_trwale", "srodki_trwale", "Środki trwałe", "Księgowość", TOR_OBA, "4"),
    EkranGui("remanenty", "remanenty", "Remanenty", "Księgowość", TOR_KPIR, "4"),
    EkranGui("ksiegi_plan_kont", "plan_kont", "Plan kont", "Księgowość", TOR_KSIEGI_HANDLOWE, "5"),
    EkranGui("ksiegi_dziennik", "dziennik", "Dziennik", "Księgowość", TOR_KSIEGI_HANDLOWE, "5"),
    EkranGui("ksiegi_obroty_salda", "obroty_salda", "Obroty i salda", "Księgowość", TOR_KSIEGI_HANDLOWE, "5"),
    EkranGui("sprawozdanie", "sprawozdanie", "Sprawozdanie finansowe", "Księgowość", TOR_KSIEGI_HANDLOWE, "5"),
    EkranGui("ksiegi_polityka", "polityka", "Polityka rachunkowości", "Księgowość", TOR_KSIEGI_HANDLOWE, "5"),
    EkranGui("zamkniecia", "zamkniecia", "Zamknięcia", "Księgowość", TOR_OBA, "4"),
    EkranGui("podatki", "podatki", "Podatki", "Podatki i deklaracje", TOR_JDG, "3"),
    EkranGui("ryczalt", "ryczalt", "Ryczałt", "Podatki i deklaracje", TOR_JDG, "2"),
    EkranGui("cit", "cit", "Podatek CIT", "Podatki i deklaracje", TOR_KSIEGI_HANDLOWE, "4"),
    EkranGui("estonski", "estonski", "Estoński CIT", "Podatki i deklaracje", TOR_KSIEGI_HANDLOWE, "5e"),
    EkranGui("jpk_kr_pd", "jpk_kr_pd", "JPK_KR_PD", "Podatki i deklaracje", TOR_KSIEGI_HANDLOWE, "4"),
    EkranGui("podatki_lokalne", "podatki_lokalne", "Podatki lokalne", "Podatki i deklaracje", TOR_KPIR, "3"),
    EkranGui(
        "czynnosci_cywilnoprawne",
        "czynnosci_cywilnoprawne",
        "Czynności cywilnoprawne (PCC)",
        "Podatki i deklaracje",
        TOR_KPIR,
        "3",
    ),
    EkranGui("vat_jpk", "vat_jpk", "VAT i JPK", "Podatki i deklaracje", TOR_OBA, "4"),
    EkranGui("ile_odlozyc", "ile_odlozyc", "Ile odłożyć", "Podatki i deklaracje", TOR_OBA, "3"),
    EkranGui("vat_ue", "vat_ue", "VAT-UE", "Podatki i deklaracje", TOR_OBA, "4"),
    EkranGui("sme", "sme", "Zwolnienie SME", "Podatki i deklaracje", TOR_OBA, "5"),
    EkranGui("oss", "oss", "OSS", "Podatki i deklaracje", TOR_OBA, "4"),
    EkranGui("rozliczenie_roczne", "rozliczenie_roczne", "Rozliczenie roczne", "Podatki i deklaracje", TOR_JDG, "4"),
    EkranGui("pit11_danina", "pit11_danina", "PIT-11 i danina", "Podatki i deklaracje", TOR_JDG, "4"),
    EkranGui("kontrahenci", "kontrahenci", "Kontrahenci", "Kartoteki", TOR_OBA, "2"),
    EkranGui("korespondencja_urzedu", "korespondencja_urzedu", "Korespondencja z urzędem", "Kartoteki", TOR_OBA, "5"),
    EkranGui("rachunki_bankowe", "rachunki_bankowe", "Rachunki bankowe", "Kartoteki", TOR_OBA, "5"),
    EkranGui("wspolnicy_spolki", "wspolnicy_spolki", "Wspólnicy spółki cywilnej", "Kartoteki", TOR_SPOLKA_CYWILNA, "5"),
    EkranGui("profile_podatkowe", "profile_podatkowe", "Profile podatkowe", "Kartoteki", TOR_JDG, "5"),
    EkranGui("postepowania_podatkowe", "postepowania_podatkowe", "Postępowania podatkowe", "Kartoteki", TOR_OBA, "5"),
    EkranGui("profile_ubezpieczeniowe", "profile_ubezpieczeniowe", "Profile ubezpieczeniowe", "Kartoteki", TOR_JDG, "5"),
    EkranGui("kartoteka_placowa", "kartoteka_placowa", "Osoby i umowy", "Kartoteki", TOR_OBA, "5"),
    EkranGui("import_historii", "import_historii", "Import historii", "Kartoteki", TOR_OBA, "5"),
    EkranGui("lista_plac", "lista_plac", "Lista płac", "Płace", TOR_OBA, "5b"),
    EkranGui("dra_rca_platnika", "dra_rca_platnika", "DRA i RCA płatnika", "Płace", TOR_OBA, "5c"),
    EkranGui("deklaracje_place", "deklaracje_place", "PIT-4R i PIT-11", "Płace", TOR_OBA, "5d"),
    EkranGui("historia", "historia", "Historia", "", TOR_OBA, "1e"),
    EkranGui("centrum_podmioty", "centrum_podmioty", "Podmioty", "Centrum systemu", TOR_OBA, "5"),
    EkranGui("centrum_ustawienia_firmy", "centrum_ustawienia_firmy", "Ustawienia firmy", "Centrum systemu", TOR_OBA, "5"),
    EkranGui("centrum_backup", "centrum_backup", "Backup", "Centrum systemu", TOR_OBA, "5"),
    EkranGui("centrum_diagnostyka", "centrum_diagnostyka", "Diagnostyka", "Centrum systemu", TOR_OBA, "1e"),
    EkranGui("ustawienia", "ustawienia", "Ustawienia", "Centrum systemu", TOR_OBA, "5"),
)

ELEMENTY: tuple[ElementGui, ...] = (
    ElementGui("kreator_faktury", "kreator", "gui/kreator_faktury.py", "Kreator wystawienia faktury", "2"),
    ElementGui("dialogi", "dialogi", "gui/dialogi.py", "Wspólne potwierdzenia operacji nieodwracalnych", "3"),
    ElementGui("dialogi_faktury", "dialogi", "gui/dialogi_faktury.py", "Dialogi faktur sprzedaży", "2"),
    ElementGui("dialogi_plany_faktur", "dialogi", "gui/dialogi_plany_faktur.py", "Dialogi planów faktur (podgląd, zatwierdzenie, odrzucenie)", "2"),
    ElementGui("dialogi_ksef", "dialogi", "gui/dialogi_ksef.py", "Dialogi KSeF (pobranie, księgowanie, środowisko)", "2"),
    ElementGui("dialogi_vat_rr", "dialogi", "gui/dialogi_vat_rr.py", "Dialogi faktur VAT RR (rolnik, wystawienie, zapłata)", "2"),
    ElementGui("dialogi_proby_ksef", "dialogi", "gui/dialogi_proby_ksef.py", "Rozstrzyganie prób wysyłki do KSeF", "2"),
    ElementGui("dialogi_wezwanie", "dialogi", "gui/dialogi_wezwanie.py", "Wezwanie do zapłaty (odsetki, rekompensata)", "2"),
    ElementGui("dialogi_vat_kasowy", "dialogi", "gui/dialogi_vat_kasowy.py", "Zapłata na metodzie kasowej", "2"),
    ElementGui("dialogi_jpk", "dialogi", "gui/dialogi_jpk.py", "Dialogi JPK", "4"),
    ElementGui(
        "dialogi_cit8", "dialogi", "gui/dialogi_cit8.py",
        "Zeznanie CIT-8 jako plik XML: odpowiedzi, strata, odliczenie straty i eksport", "4",
    ),
    ElementGui(
        "dialogi_sprawozdanie", "dialogi", "gui/dialogi_sprawozdanie.py",
        "e-Sprawozdanie: zatrudnienie, podpis, teksty i zapis XML", "5",
    ),
    ElementGui(
        "dialogi_vat_spolki", "dialogi", "gui/dialogi_vat_spolki.py",
        "Kartoteka statusu VAT spółki na ekranie VAT i JPK (tor ksiąg handlowych)", "4",
    ),
    ElementGui(
        "dialogi_korekty_vat", "dialogi", "gui/dialogi_korekty_vat.py",
        "Korekty odliczenia VAT na ekranie VAT i JPK: pojazd, zmiana przeznaczenia, ulga na złe długi", "4",
    ),
    ElementGui(
        "dialogi_edeklaracje", "dialogi", "gui/dialogi_edeklaracje.py", "Wysyłka zeznania do bramki testowej e-Deklaracji", "w3"
    ),
    ElementGui(
        "dialogi_pit36l_xml", "dialogi", "gui/dialogi_pit36l_xml.py", "Zapis zeznania PIT-36L za rok jako XML", "w3"
    ),
    ElementGui(
        "dialogi_pit36_xml",
        "dialogi",
        "gui/dialogi_pit36_xml.py",
        "Zapis zeznania PIT-36 za rok jako XML i dane zeznania (adres, małżonek)",
        "w3",
    ),
    ElementGui(
        "dialogi_decyzje_organu",
        "dialogi",
        "gui/dialogi_decyzje_organu.py",
        "Decyzje organu o ratach: lista rat, dodanie decyzji, wpłata raty, usunięcie",
        "w3",
    ),
    ElementGui(
        "dialogi_rachunek_vat",
        "dialogi",
        "gui/dialogi_rachunek_vat.py",
        "Rachunek VAT: wnioski o przekazanie środków (art. 108b), postanowienia i zapłaty z rachunku VAT przed terminem",
        "w3",
    ),
    ElementGui(
        "dialogi_dra_kedu", "dialogi", "gui/dialogi_dra_kedu.py", "Zapis DRA za miesiąc w KEDU 5.7 i odnotowanie złożenia", "w3"
    ),
    ElementGui(
        "dialogi_zgloszenia_zus", "dialogi", "gui/dialogi_zgloszenia_zus.py",
        "Zgłoszenia ZUS w KEDU 5.7 na ekranie Osoby i umowy: ZUA, ZZA, ZWUA dla każdej formy", "5",
    ),
    ElementGui(
        "dialogi_wspolnik",
        "dialogi",
        "gui/dialogi_wspolnik.py",
        "Wspólnik jednoosobowej spółki z o.o.: okres w kartotece, tytuł składek, składka zdrowotna",
        "w3",
    ),
    ElementGui(
        "dialogi_ubezpieczenie",
        "dialogi",
        "gui/dialogi_ubezpieczenie.py",
        "Podstawa z etatu osoby: dialog wspólny dla ekranów Profile ubezpieczeniowe i Osoby i umowy",
        "5",
    ),
    ElementGui(
        "dialogi_dra_rca",
        "dialogi",
        "gui/dialogi_dra_rca.py",
        "DRA i RCA płatnika: wymóg, plik KEDU, odnotowanie, wpłata składek, nkup i QR",
        "5c",
    ),
    ElementGui("dialogi_srodki_trwale", "dialogi", "gui/dialogi_srodki_trwale.py", "Dialogi środków trwałych", "4"),
    ElementGui(
        "zakonczenie_dzialalnosci",
        "sekcja",
        "gui/zakonczenie_dzialalnosci.py",
        "Zakończenie działalności JDG na ekranie Remanenty: data, spis z natury, wykaz składników",
        "4",
    ),
    ElementGui("eksport_ksiegi", "akcja_menu", "gui/okno_glowne.py", "Akcja „Eksportuj księgę” (okno_glowne._eksportuj_ksiege)", "1e"),
    ElementGui("menu_diagnostyka", "akcja_menu", "gui/okno_glowne.py", "Menu pod awatarem: Diagnostyka", "1e"),
    ElementGui("menu_ustawienia", "akcja_menu", "gui/okno_glowne.py", "Menu pod awatarem: Ustawienia", "5"),
    ElementGui("menu_o_programie", "akcja_menu", "gui/okno_glowne.py", "Menu pod awatarem: O programie…", "5"),
    ElementGui("wybor_roku", "powloka", "gui/szkielet.py", "Wybór miesiąca w nagłówku okna (‹ › i menu roku)", "1e"),
    ElementGui("pasek_srodowiska", "powloka", "gui/pasek_srodowiska.py", "Pasek środowiska KSeF (test/produkcja)", "5"),
    ElementGui("ekran_awaryjny", "powloka", "gui/ekran_awaryjny.py", "Ekran awaryjny (baza niedostępna)", "1e"),
)

# „tylko CLI" (klucz ekranu albo elementu → powód).
#: Pusty, dopóki właściciel żadnej nie podjął; wpis zastępuje odpowiednik
# na stronie w teście.
TYLKO_CLI: dict[str, str] = {}


def ekran(klucz: str) -> EkranGui:
    for wpis in EKRANY:
        if wpis.klucz == klucz:
            return wpis
    raise KeyError(f"Ekranu {klucz!r} nie ma w tabeli web/ekrany_gui.py.")


def klucze_elementow() -> frozenset[str]:
    return frozenset(e.klucz for e in ELEMENTY)
