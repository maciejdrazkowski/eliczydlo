"""Ekran „Historia i potwierdzenia".

Widok ODCZYTOWY nad `uslugi.historia`. Nie ma tu ani jednej operacji
mutującej i to nie jest wybór estetyczny: `dziennik_zdarzen` jest
dziennikiem audytowym typu append-only, a widok, który przy okazji coś w
nim zmienia, unieważnia jedyny ślad, po którym da się odtworzyć, co
program zrobił. Ekran nie zapisuje nawet faktu, że ktoś go otworzył.

## Czego tu nie ma — i dlaczego

1. **Filtr `Wersja: Pierwotna i korekty`.** Dziennik nie wersjonuje
   wpisów i nie wiąże korekty z korygowanym wpisem — korekta jest
   OSOBNYM zdarzeniem. Filtr po osi, której nie
   ma, byłby zmyśleniem; na jego miejscu stoi zdanie mówiące wprost, że
   tej osi nie ma (`_ZDANIE_BEZ_WERSJI`). To samo dotyczy rubryki
   `Wersja` w panelu szczegółów.
2. **Filtr po PODMIOCIE.** Każdy podmiot ma własną bazę (migracja
   0016), więc w obrębie jednego połączenia wszystkie wpisy należą do
   tego samego podmiotu i filtr zwracałby zawsze wszystko albo nic.
   Podmiot jest w pasku górnym okna — tam, gdzie go widać niezależnie od
   ekranu.
3. **Panel „Dostępne pliki" (JPK_V7M.xml, UPO) z przyciskami pobrania.**
   Pliki wysyłek żyją w `jpk`/`ksef` i mają własne bramy;
   `uslugi.historia` odpowiada wyłącznie na pytanie „co się działo i
   kiedy". Dwa wiersze z wygaszonymi przyciskami udawałyby, że ekran wie
   o istnieniu tych plików.
4. **Rubryki `Hash (SHA-256)`, `Numer referencyjny`, `Przesłano`,
   `Powiązane zobowiązanie` panelu szczegółów.** `WpisHistorii` ma
   `dane_przed`/`dane_po` jako SUROWY JSON i nic ponadto — te cztery
   rubryki bywają w tym JSON-ie, a bywa, że ich tam nie ma. Panel
   pokazuje więc wszystkie pola stanu (`opis_danych`), zamiast wybierać z niego cztery pola i
   milczeć, gdy ich zabraknie.
5. **Oś czasu z kolorowymi kółkami po lewej stronie listy.** To jest
   rysunek tej samej informacji, którą niesie kolumna „Status" — nie
   dokłada faktu, a kosztuje własnego delegata rysującego.

## Dwa różne zera

`StronaHistorii.pusta_z_filtru` rozróżnia „dziennik jest pusty" od
„filtr wyciął wszystko" i ekran MUSI to rozróżnienie przenieść: świeża
instalacja dostałaby inaczej zdanie o źle dobranym filtrze, a właściciel
szukający jednej operacji — zdanie o pustej bazie. Trzecim zerem jest
stan 5 (błąd odczytu) i ma tu, jak wszędzie, własne „NIE WIADOMO".
"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    STAN_WYMAGA_UWAGI,
    STAN_ZAKONCZONO,
    Karta,
    NakladkaZajetosci,
    PigulkaStanu,
    PustyStan,
    naglowek_ekranu,
    separator,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.historia import FiltrHistorii, StronaHistorii, WpisHistorii

_POL_STRONA = "historia_strona"
_POL_SLOWNIKI = "historia_slowniki"
_POL_WPIS = "historia_wpis"

_KOLUMNY = ("Data", "Operacja", "Encja", "Status", "Źródło")

#: Napis pozycji „nie zawężaj" w każdej rozwijanej liście. `FiltrHistorii`
#: rozumie przez to PUSTY NAPIS, więc wartość pozycji (dane `UserRole`)
#: jest pusta, a widoczny napis nie — pusta pozycja w liście nie zawęża
#: niczego, o czym właściciel wiedziałby, co wybiera.
WSZYSTKIE = "Wszystkie"

#: Szerokość zamkniętej listy filtru w znakach. Domyślnie `QComboBox` żąda miejsca na najdłuższą pozycję, a pozycje
#: pochodzą z dziennika: opis zlecenia z okna rozpychał całe okno do 1518 px. Qt liczy znak jako literę X i dokłada
#: miejsce na ikonę, więc już 8 znaków to więcej niż „Wszystkie” i pięć list nie mieści się w oknie 1180 px.
_ZNAKI_FILTRU = 4

#: Operacje dziennika, które zostawia wykonawca na serwerze przy zleceniach z
#: okna pracującego na kopii (rezerwacja `command_id` przed zapisem i
#: zakończenie po nim). Surowa nazwa nic nie mówi użytkownikowi, więc lista i
#: tabela pokazują opis; filtr nadal działa na surowej nazwie.
_OPISY_OPERACJI = {
    "zdalne.rezerwacja": "Zlecenie z okna: przyjęte do wykonania",
    "zdalne.zakonczenie": "Zlecenie z okna: zakończone",
    "zamkniecie_miesiaca": "Zamknięcie miesiąca",
    "zamkniecie_miesiaca.mimo_ostrzezen": "Zamknięcie miesiąca mimo ostrzeżeń",
    "faktura_wyslana_ksef": "Faktura wysłana do KSeF",
    "faktura_odrzucona_ksef": "Faktura odrzucona przez KSeF",
    "faktura_offline": "Faktura wystawiona offline",
    "faktura_zbudowana": "Faktura zbudowana (XML)",
    "rezerwacja_numeru_faktury": "Rezerwacja numeru faktury",
    "import_wyciagu": "Import wyciągu bankowego",
    "import_pozycji_wyciagu": "Import pozycji wyciągu",
    "dopasowanie_platnosci": "Dopasowanie płatności do faktury",
    "ksiegowanie_faktury_zakupu": "Zaksięgowanie faktury zakupu w KPiR",
    "ksiegowanie_przychodu": "Zaksięgowanie przychodu w KPiR",
    "remanent_poczatkowy": "Remanent początkowy",
    "remanent_miesieczny": "Remanent miesięczny",
    "generacja_jpk_v7m": "Wygenerowanie JPK_V7M",
    "generacja_jpk_v7k": "Wygenerowanie JPK_V7K",
    "otwarcie_okresu_obrotowego": "Otwarcie okresu obrotowego",
    "utworzenie_dekretu": "Utworzenie dekretu",
    "zatwierdzenie_dekretu": "Zatwierdzenie dekretu",
    "storno_czerwone": "Storno dekretu",
}

#: Encje dziennika (kolumna „Encja”) po polsku. Nieznana encja zostaje bez zmian.
_OPISY_ENCJI = {
    "bank_wyciag": "Wyciąg bankowy",
    "dekret": "Dekret",
    "faktura_sprzedazy": "Faktura sprzedaży",
    "jpk_v7k": "JPK_V7K",
    "jpk_v7m": "JPK_V7M",
    "konto": "Konto",
    "kpir_wpis": "Wpis KPiR",
    "ksef_pull": "Pobranie z KSeF",
    "lista_plac": "Lista płac",
    "okres_obrotowy": "Okres obrotowy",
    "remanent": "Remanent",
    "remanent_miesieczny": "Remanent miesięczny",
    "roznica_kursowa": "Różnica kursowa",
    "roznica_podatkowa": "Różnica podatkowa",
    "srodek_trwaly": "Środek trwały",
    "wyciag_pozycja": "Pozycja wyciągu",
    "zamkniecie_miesiaca": "Zamknięcie miesiąca",
}

#: Źródło polecenia (kolumna „Źródło”) po polsku. Nieznane źródło zostaje bez zmian.
_OPISY_ZRODEL = {
    "cli": "wiersz poleceń",
    "gui": "okno",
    "web": "strona",
    "worker": "zadanie w tle",
    "test": "test",
    "auto": "automatycznie",
}

#: Klucze pól `dane_przed`/`dane_po` po polsku. Nieznany klucz zostaje bez zmian, więc żadne pole nie znika.
_NAZWY_POL_DANYCH = {
    "data": "data",
    "faktura_id": "faktura (id)",
    "faktura_zakupu_id": "faktura zakupu (id)",
    "id": "id",
    "ile_kont": "liczba kont",
    "kpir_wpis_id": "wpis KPiR (id)",
    "miesiac": "miesiąc",
    "nip": "NIP",
    "nip_kontrahenta": "NIP kontrahenta",
    "numer": "numer",
    "okres": "okres",
    "rok": "rok",
    "srodowisko": "środowisko",
    "status": "status",
    "suma_kontrolna": "suma kontrolna",
    "uzasadnienie": "uzasadnienie",
    "wartosc": "wartość",
    "wynik": "wynik",
}


def opis_operacji(operacja: str) -> str:
    """Operacja z dziennika po ludzku; nieznana zostaje bez zmian. Sufiks
    `.nieudana` (wpis nieudanej operacji) zostaje przy opisie."""
    podstawa, kropka, sufiks = operacja.partition(".nieudana")
    opis = _OPISY_OPERACJI.get(podstawa)
    if opis is None:
        return operacja
    return opis + (" (nieudane)" if kropka and not sufiks else "")


def opis_encji(encja: str) -> str:
    """Encja z dziennika po polsku; nieznana zostaje bez zmian."""
    return _OPISY_ENCJI.get(encja, encja)


def opis_zrodla(zrodlo: str) -> str:
    """Źródło polecenia po polsku; nieznane zostaje bez zmian."""
    return _OPISY_ZRODEL.get(zrodlo, zrodlo)


def _wartosc_tekst(wartosc: object) -> str:
    if wartosc is None:
        return "brak"
    if wartosc is True:
        return "tak"
    if wartosc is False:
        return "nie"
    if isinstance(wartosc, str):
        return wartosc
    return json.dumps(wartosc, ensure_ascii=False)


def opis_danych(surowy: str) -> str:
    """Stan z dziennika (`dane_przed` / `dane_po`) jako wiersze „nazwa: wartość”.

    Każde pole zostaje na ekranie: klucz idzie przez `_NAZWY_POL_DANYCH`, a gdy go tam nie ma,
    zostaje surowy. Gdy zapis nie jest obiektem JSON, zwracany jest tekst bez zmian, żeby nic nie zniknęło."""
    if not surowy:
        return "—"
    try:
        dane = json.loads(surowy)
    except json.JSONDecodeError:
        return surowy
    if not isinstance(dane, dict):
        return surowy
    wiersze = [
        f"  {_NAZWY_POL_DANYCH.get(klucz, klucz)}: {_wartosc_tekst(wartosc)}"
        for klucz, wartosc in dane.items()
    ]
    return "\n".join(wiersze) or "—"


#: Napisy filtru „Status" -> wartości `uslugi.historia.Status`.
_STATUSY: tuple[tuple[str, str], ...] = (
    (WSZYSTKIE, "wszystkie"),
    ("Udane", "udane"),
    ("Nieudane", "nieudane"),
)

_ZDANIE_BEZ_WERSJI = (
    "Filtru „Wersja (Pierwotna i korekty)” tu nie ma "
    "i nie będzie, dopóki dziennik nie wiąże korekty z korygowanym "
    "wpisem: korekta jest osobnym zdarzeniem i widać ją na liście jako "
    "osobny wiersz, a nie jako wersję wiersza wcześniejszego."
)

_TEKST_LADOWANIA = "Ładowanie…"

#: Stan 5 (błąd odczytu) — jedno zdanie, jedna stała, patrz
#: `screens/skrzynka.py`.
POWOD_BLAD_ODCZYTU = (
    "NIE WIADOMO — nie udało się odczytać dziennika. To NIE znaczy „nic się "
    "nie działo”. Napraw przyczynę błędu i naciśnij „Pokaż” ponownie."
)


def _zwezona(lista: QComboBox) -> QComboBox:
    """Lista, której szerokość nie zależy od treści; dłuższa pozycja kończy się wielokropkiem."""
    lista.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    lista.setMinimumContentsLength(_ZNAKI_FILTRU)
    return lista


class EkranHistoria(QWidget):
    """Dziennik zdarzeń: filtry, strona wyników, panel szczegółów."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._strona: StronaHistorii | None = None
        self._wpisy: tuple[WpisHistorii, ...] = ()
        self._numer_strony = 1
        self._zaznaczony: WpisHistorii | None = None

        self._naglowek = naglowek_ekranu("Historia i potwierdzenia")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        self._filtr_okres = self._nowa_lista()
        self._filtr_encja = self._nowa_lista()
        self._filtr_operacja = self._nowa_lista()
        self._filtr_zrodlo = self._nowa_lista()
        # Status budowany OSOBNO, bez `_nowa_lista`: tamta dokłada
        # własną pozycję „Wszystkie" o pustej wartości, a `FiltrHistorii
        # .status` pustego napisu nie zna — jego „nie zawężaj" nazywa się
        # `"wszystkie"`. Zbudowany tamtą metodą miałby dwie pozycje
        # „Wszystkie" pod rząd i każdy numer przesunięty o jeden.
        self._filtr_status = _zwezona(QComboBox())
        for napis, wartosc in _STATUSY:
            self._filtr_status.addItem(napis, wartosc)
        self._filtr_status.currentIndexChanged.connect(self._filtr_zmieniony)

        self._przycisk_wyczysc = QPushButton("Wyczyść filtry")
        self._przycisk_wyczysc.clicked.connect(self._wyczysc_filtry)

        self._zdanie_bez_wersji = QLabel(_ZDANIE_BEZ_WERSJI)
        self._zdanie_bez_wersji.setProperty("rola", "podpis")
        self._zdanie_bez_wersji.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        # Każda kolumna ma szerokość treści, a nadmiar przewija się w bok. Kolumna rozciągana w oknie 1180 px
        # zwijała się do zera i ginęła nazwa operacji.
        naglowek_tabeli.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.itemSelectionChanged.connect(self._zaznaczenie_zmienione)

        # Pusta tabela ustępuje wyjaśnieniu, ale TYLKO w stanie 3
        # (dziennik naprawdę pusty, `_zdanie_dla` gałąź trzecia) zastępuje
        # tabelę `_pusty_stan` — stan 4 (pusty PO filtrze) zostaje w
        # `_zdanie_stanu` nad tabelą, bo tabela wtedy nie jest fałszywie
        # pusta z powodu braku danych, tylko zawężona filtrem.
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_tabela = QStackedWidget()
        self._stos_tabela.addWidget(self._tabela)
        self._stos_tabela.addWidget(self._pusty_stan)

        self._zdanie_stanu = QLabel(_TEKST_LADOWANIA)
        self._zdanie_stanu.setWordWrap(True)

        self._przycisk_poprzednia = QPushButton("‹ Poprzednia")
        self._przycisk_poprzednia.clicked.connect(self._poprzednia_strona)
        self._przycisk_nastepna = QPushButton("Następna ›")
        self._przycisk_nastepna.clicked.connect(self._nastepna_strona)
        self._zakres = QLabel("")

        self._szczegoly = self._zbuduj_szczegoly()
        self._zbuduj_uklad()

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for identyfikator in (_POL_STRONA, _POL_SLOWNIKI, _POL_WPIS):
            router.zarejestruj(identyfikator, self._blad)

        self._ustaw_szczegoly(None)
        self._ustaw_stan_stronicowania()

    # ------------------------------------------------------------------
    # Budowa układu
    # ------------------------------------------------------------------

    def _nowa_lista(self) -> QComboBox:
        lista = _zwezona(QComboBox())
        lista.addItem(WSZYSTKIE, "")
        lista.currentIndexChanged.connect(self._filtr_zmieniony)
        return lista

    def _zbuduj_filtry(self) -> QGridLayout:
        siatka = QGridLayout()
        siatka.setHorizontalSpacing(styl.ODSTEP_L)
        siatka.setVerticalSpacing(styl.ODSTEP_XS)
        # Filtry „Typ” są dwa, bo `dziennik_zdarzen` ma dwie różne
        # kolumny, które jeden filtr by obiecywał — `encja` (czego
        # dotyczyło) i `operacja` (co zrobiono). Zlanie ich w jedną listę
        # kazałoby wybierać między „wszystkie operacje na fakturze" a
        # „zaksięgowanie czegokolwiek", i jednego z tych dwóch pytań nie
        # dałoby się w ogóle zadać.
        pola = (
            ("Okres", self._filtr_okres),
            ("Typ — czego dotyczy", self._filtr_encja),
            ("Typ — co zrobiono", self._filtr_operacja),
            ("Status", self._filtr_status),
            ("Źródło", self._filtr_zrodlo),
        )
        for kolumna, (etykieta, kontrolka) in enumerate(pola):
            podpis = QLabel(etykieta)
            podpis.setProperty("rola", "podpis")
            siatka.addWidget(podpis, 0, kolumna)
            siatka.addWidget(kontrolka, 1, kolumna)
            siatka.setColumnStretch(kolumna, 1)
        siatka.addWidget(self._przycisk_wyczysc, 1, len(pola))
        return siatka

    def _zbuduj_szczegoly(self) -> Karta:
        karta = Karta("Szczegóły zdarzenia")

        self._szczegoly_tytul = QLabel()
        self._szczegoly_tytul.setProperty("rola", "naglowek-karty")
        self._szczegoly_tytul.setWordWrap(True)
        self._pigulka_statusu = PigulkaStanu(STAN_NIEZNANY, "—")

        gora = QHBoxLayout()
        gora.setSpacing(styl.ODSTEP_S)
        gora.addWidget(self._szczegoly_tytul, 1)
        gora.addWidget(self._pigulka_statusu, 0, Qt.AlignmentFlag.AlignTop)

        self._szczegoly_fakty = QLabel()
        self._szczegoly_fakty.setWordWrap(True)

        self._szczegoly_dane = QLabel()
        self._szczegoly_dane.setObjectName("historia_dane")
        self._szczegoly_dane.setWordWrap(True)
        self._szczegoly_dane.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._szczegoly_brak_plikow = QLabel(
            "Panelu „Dostępne pliki” (XML, UPO) tu nie ma. Dziennik "
            "zdarzeń nie prowadzi rejestru plików wysyłki — te leżą w module "
            "JPK/KSeF i mają własne ekrany."
        )
        self._szczegoly_brak_plikow.setProperty("rola", "podpis")
        self._szczegoly_brak_plikow.setWordWrap(True)

        karta.uklad.addLayout(gora)
        karta.dodaj(self._szczegoly_fakty)
        karta.dodaj(separator())
        karta.dodaj(self._szczegoly_dane)
        karta.dodaj(separator())
        karta.dodaj(self._szczegoly_brak_plikow)
        karta.uklad.addStretch(1)
        return karta

    def _zbuduj_uklad(self) -> None:
        stronicowanie = QHBoxLayout()
        stronicowanie.setSpacing(styl.ODSTEP_S)
        stronicowanie.addWidget(self._zakres)
        stronicowanie.addStretch(1)
        stronicowanie.addWidget(self._przycisk_poprzednia)
        stronicowanie.addWidget(self._przycisk_nastepna)

        lewa = QWidget()
        kolumna_lewa = QVBoxLayout(lewa)
        kolumna_lewa.setContentsMargins(0, 0, 0, 0)
        kolumna_lewa.setSpacing(styl.ODSTEP_S)
        kolumna_lewa.addWidget(self._zdanie_stanu)
        kolumna_lewa.addWidget(self._stos_tabela, 1)
        kolumna_lewa.addLayout(stronicowanie)

        prawa = QScrollArea()
        prawa.setWidget(self._szczegoly)
        prawa.setWidgetResizable(True)
        prawa.setFrameShape(QScrollArea.Shape.NoFrame)
        prawa.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        srodek = QHBoxLayout()
        srodek.setSpacing(styl.ODSTEP_L)
        srodek.addWidget(lewa, 3)
        srodek.addWidget(prawa, 2)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(self._zbuduj_filtry())
        uklad.addWidget(self._zdanie_bez_wersji)
        uklad.addLayout(srodek, 1)

    # ------------------------------------------------------------------
    # Filtr
    # ------------------------------------------------------------------

    def filtr(self) -> FiltrHistorii:
        """Stan pięciu list jako `FiltrHistorii`. Wartości biorą się z
        danych pozycji (`UserRole`), a nie z jej NAPISU — napis „Udane"
        nie jest wartością `Status`, a „Wszystkie" nie jest pustym
        napisem, choć znaczy dokładnie to samo."""
        return FiltrHistorii(
            okres=str(self._filtr_okres.currentData() or ""),
            encja=str(self._filtr_encja.currentData() or ""),
            operacja=str(self._filtr_operacja.currentData() or ""),
            zrodlo=str(self._filtr_zrodlo.currentData() or ""),
            status=str(self._filtr_status.currentData() or "wszystkie"),  # type: ignore[arg-type]
        )

    def _filtr_zmieniony(self, _numer: int) -> None:
        """Zmiana filtru wraca na stronę PIERWSZĄ.

        Bez tego zawężenie zrobione na stronie trzeciej pyta o trzecią
        stronę wyniku, który ma teraz jedną — `uslugi.historia.strona`
        oddaje wtedy pustą listę bez wyjątku (tak ma być), a ekran
        pokazałby „filtr wyciął wszystko" nad wynikiem, w którym coś
        jest. Ta jedna linijka jest całą obsługą przypadku, który tamten
        docstring zostawia ekranowi."""
        self._numer_strony = 1
        self.odswiez()

    def _wyczysc_filtry(self) -> None:
        for lista in (
            self._filtr_okres,
            self._filtr_encja,
            self._filtr_operacja,
            self._filtr_zrodlo,
            self._filtr_status,
        ):
            poprzednio = lista.blockSignals(True)
            try:
                lista.setCurrentIndex(0)
            finally:
                lista.blockSignals(poprzednio)
        # Jedno odświeżenie na całe czyszczenie, nie pięć: bez blokady
        # sygnałów wyżej każda z pięciu list zleciłaby własne pobranie, a
        # cztery pierwsze pytałyby o filtr, którego właściciel nigdy nie
        # widział.
        self._numer_strony = 1
        self.odswiez()

    # ------------------------------------------------------------------
    # Pobieranie danych
    # ------------------------------------------------------------------

    def odswiez(self) -> None:
        """Zleca stronę wyników i (za każdym razem) słowniki filtrów.

        Słowniki idą RAZEM ze stroną, bo ich zawartość pochodzi ze stanu
        dziennika, a ten rośnie przy każdej operacji programu: lista
        okresów zbudowana raz przy starcie nie miałaby miesiąca, w którym
        właściciel akurat pracuje."""
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_SLOWNIKI, polecenia.pobierz_slowniki_historii
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_STRONA,
            polecenia.pobierz_strone_historii,
            self.filtr(),
            self._numer_strony,
        )

    def _poprzednia_strona(self) -> None:
        if self._numer_strony > 1:
            self._numer_strony -= 1
            self.odswiez()

    def _nastepna_strona(self) -> None:
        strona = self._strona
        if strona is not None and self._numer_strony < strona.liczba_stron:
            self._numer_strony += 1
            self.odswiez()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Dziennik jednego podmiotu pokazany pod nazwą drugiego byłby tu
        najgorszym możliwym błędem: to jest ekran, na którym się
        SPRAWDZA, co program zrobił.

        metoda niżej nie woła `_ustaw_
        zajety(False)` wprost — zlecenie w locie z opuszczonego podmiotu
        nigdy nie wróci na ten ekran (`_kontekst.przyjmij` odrzuci je
        jako zaległe), więc bez jawnego `ukryj` tutaj zasłona
        zostałaby stanem NA STAŁE. Wzorzec: `bank.py::_podmiot_zmieniony`."""
        self._zaslona.ukryj()
        self._strona = None
        self._numer_strony = 1
        self._wyczysc_widok()
        self._zdanie_stanu.setText(_TEKST_LADOWANIA)

    def _wyczysc_widok(self) -> None:
        self._wpisy = ()
        self._tabela.setRowCount(0)
        # Ładowanie/błąd/zmiana podmiotu pokazują TABELĘ (pustą, bez
        # twierdzenia), nie `_pusty_stan` — ekran jeszcze nic nie
        # potwierdził (ten sam wzorzec co `kontrahenci.py::
        # _podmiot_zmieniony`).
        self._stos_tabela.setCurrentWidget(self._tabela)
        self._zakres.setText("")
        self._ustaw_szczegoly(None)
        self._ustaw_stan_stronicowania()

    # ------------------------------------------------------------------
    # Routing wyników
    # ------------------------------------------------------------------

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SLOWNIKI:
            self._ustaw_slowniki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_STRONA:
            self._ustaw_zajety(False)
            self._pokaz_strone(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_WPIS:
            self._ustaw_szczegoly(wynik)  # type: ignore[arg-type]

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STRONA:
            self._ustaw_zajety(False)
            # Stan 5. Wiersze sprzed błędu nie mogą zostać: dziennik
            # audytowy pokazany jako aktualny, a pochodzący sprzed
            # nieudanego odczytu, jest dokładnie tym, czego na tym ekranie
            # nie wolno.
            self._strona = None
            self._wyczysc_widok()
            self._zdanie_stanu.setText(POWOD_BLAD_ODCZYTU)
        pokaz_blad_domenowy(self, wyjatek)

    # ------------------------------------------------------------------
    # Widok
    # ------------------------------------------------------------------

    def _ustaw_slowniki(
        self, slowniki: tuple[tuple[str, ...], ...]
    ) -> None:
        okresy, encje, operacje, zrodla = slowniki
        for lista, wartosci, opis in (
            (self._filtr_okres, okresy, str),
            (self._filtr_encja, encje, opis_encji),
            (self._filtr_operacja, operacje, opis_operacji),
            (self._filtr_zrodlo, zrodla, opis_zrodla),
        ):
            wybrane = str(lista.currentData() or "")
            poprzednio = lista.blockSignals(True)
            try:
                lista.clear()
                lista.addItem(WSZYSTKIE, "")
                for wartosc in wartosci:
                    lista.addItem(opis(wartosc), wartosc)
                # Wybór właściciela PRZEŻYWA przebudowę listy. Bez tego
                # każde odświeżenie kasowałoby zawężenie na „Wszystkie",
                # a następne zlecenie i tak poszłoby ze STARYM filtrem —
                # ekran pokazywałby wynik zawężony pod listami mówiącymi
                # „bez zawężania".
                numer = lista.findData(wybrane)
                lista.setCurrentIndex(numer if numer >= 0 else 0)
                # Rozwinięta lista pokazuje pełne napisy, choć zamknięta jest węższa.
                lista.view().setMinimumWidth(lista.view().sizeHintForColumn(0) + 2 * styl.ODSTEP_L)
            finally:
                lista.blockSignals(poprzednio)

    def _pokaz_strone(self, strona: StronaHistorii) -> None:
        self._strona = strona
        self._wpisy = strona.wpisy
        self._numer_strony = strona.strona

        self._tabela.setRowCount(len(self._wpisy))
        for wiersz, wpis in enumerate(self._wpisy):
            for kolumna, tekst in enumerate(
                (
                    wpis.data_tekst or wpis.ts,
                    opis_operacji(wpis.operacja),
                    opis_encji(wpis.encja),
                    "Udana" if wpis.udana else "NIEUDANA",
                    opis_zrodla(wpis.zrodlo) if wpis.zrodlo else "—",
                )
            ):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))

        self._zakres.setText(strona.zakres_tekst)
        self._zdanie_stanu.setText(self._zdanie_dla(strona))
        # Stan 3 (dziennik naprawdę pusty — nie pusty PO filtrze):
        # `_pusty_stan` zastępuje tabelę.
        if not strona.wpisy and not strona.pusta_z_filtru:
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Dziennik zdarzeń jest pusty",
                opis=(
                    "Program nie zapisał jeszcze żadnej operacji w tej "
                    "bazie. To normalny stan świeżej instalacji, nie błąd."
                ),
            )
            self._stos_tabela.setCurrentWidget(self._pusty_stan)
        else:
            self._stos_tabela.setCurrentWidget(self._tabela)
        self._ustaw_stan_stronicowania()
        # Wprost, nie przez sygnał — ten sam pomiar, co w
        # `screens/skrzynka.py::_przefiltruj`: `selectRow(0)` na wierszu
        # już zaznaczonym nie emituje `itemSelectionChanged`, więc panel
        # szczegółów zostawałby pusty nad zaznaczonym wierszem po każdej
        # zmianie strony, na której zaznaczony był pierwszy wiersz.
        if self._wpisy:
            self._tabela.selectRow(0)
        else:
            self._tabela.clearSelection()
        self._zaznaczenie_zmienione()

    def _zdanie_dla(self, strona: StronaHistorii) -> str:
        """Trzy zdania na trzy różne fakty — patrz docstring modułu."""
        if strona.wpisy:
            return (
                f"{strona.zakres_tekst} zdarzeń. Zaznacz wiersz, żeby zobaczyć "
                "szczegóły."
            )
        if strona.pusta_z_filtru:
            return (
                "Filtr nie przepuścił żadnego zdarzenia. Dziennik NIE jest pusty "
                "— zmień zawężenie albo naciśnij „Wyczyść filtry”."
            )
        return (
            "Dziennik zdarzeń jest pusty — program nie zapisał jeszcze żadnej "
            "operacji w tej bazie. To normalny stan świeżej instalacji, nie błąd."
        )

    def _ustaw_stan_stronicowania(self) -> None:
        strona = self._strona
        self._przycisk_poprzednia.setEnabled(
            strona is not None and strona.strona > 1
        )
        self._przycisk_nastepna.setEnabled(
            strona is not None and strona.strona < strona.liczba_stron
        )

    # ------------------------------------------------------------------
    # Panel szczegółów
    # ------------------------------------------------------------------

    def _zaznaczenie_zmienione(self) -> None:
        wiersz = self._tabela.currentRow()
        model = self._tabela.selectionModel()
        if 0 <= wiersz < len(self._wpisy) and model is not None and model.hasSelection():
            # Ponowny odczyt POJEDYNCZEGO wpisu, choć lista niesie już
            # komplet pól: `uslugi.historia.wpis` zwraca `None`, gdy wpisu
            # nie ma, i to jest jedyny sposób, żeby ekran otwarty na starym
            # zaznaczeniu dowiedział się, że patrzy na coś, czego już nie
            # widać. Panel składany wyłącznie z listy nigdy by się o tym
            # nie dowiedział.
            self._kontekst.wyslij(
                self._watek,
                _POL_WPIS,
                polecenia.pobierz_wpis_historii,
                self._wpisy[wiersz].id,
            )
            return
        self._ustaw_szczegoly(None)

    def _ustaw_szczegoly(self, wpis: WpisHistorii | None) -> None:
        self._zaznaczony = wpis
        if wpis is None:
            self._szczegoly_tytul.setText("")
            self._pigulka_statusu.ustaw(STAN_NIEZNANY, "—")
            self._szczegoly_fakty.setText(
                "Zaznacz wiersz listy, żeby zobaczyć szczegóły zdarzenia."
            )
            self._szczegoly_dane.setText("")
            return

        self._szczegoly_tytul.setText(f"{opis_operacji(wpis.operacja)} — {opis_encji(wpis.encja)}")
        self._pigulka_statusu.ustaw(
            STAN_ZAKONCZONO if wpis.udana else STAN_WYMAGA_UWAGI,
            "Udana" if wpis.udana else "NIEUDANA",
        )
        wiersze = [
            f"Kiedy: {wpis.data_tekst or wpis.ts}",
            f"Okres zapisu: {wpis.okres or '—'}",
            f"Encja: {opis_encji(wpis.encja)}"
            + (f" (id {wpis.encja_id})" if wpis.encja_id is not None else ""),
            f"Źródło: {opis_zrodla(wpis.zrodlo) if wpis.zrodlo else 'nie zapisano'}",
            f"Powód: {wpis.powod or 'nie podano'}",
            f"Identyfikator polecenia: {wpis.command_id or '—'}",
        ]
        self._szczegoly_fakty.setText("\n".join(wiersze))

        self._szczegoly_dane.setText(
            "Stan przed:\n"
            + opis_danych(wpis.dane_przed)
            + "\nStan po:\n"
            + opis_danych(wpis.dane_po)
        )

    def zaznaczony_wpis(self) -> WpisHistorii | None:
        return self._zaznaczony

    # ------------------------------------------------------------------
    # Stan kontrolek
    # ------------------------------------------------------------------

    def _ustaw_zajety(self, zajety: bool) -> None:
        for kontrolka in (
            self._filtr_okres,
            self._filtr_encja,
            self._filtr_operacja,
            self._filtr_zrodlo,
            self._filtr_status,
            self._przycisk_wyczysc,
        ):
            kontrolka.setEnabled(not zajety)
        if zajety:
            self._przycisk_poprzednia.setEnabled(False)
            self._przycisk_nastepna.setEnabled(False)
            self._zdanie_stanu.setText(_TEKST_LADOWANIA)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._ustaw_stan_stronicowania()
            self._zaslona.ukryj()
