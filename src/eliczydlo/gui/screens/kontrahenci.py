"""Ekran Kontrahenci (wiersz 5): lista z
cache (NIP, nazwa, adres, status VAT, data weryfikacji), sprawdzenie NIP
na żądanie.

Druga sekcja ekranu („Do zapłaty — rachunki do sprawdzenia")
odpowiada na inne pytanie niż lista wyżej: nie „kto to jest", tylko „czy
wolno przelać". Faktury od 15 000 zł, dla których nie ma jeszcze
potwierdzenia rachunku w wykazie MF, muszą być widoczne bez szukania —
zapłata na rachunek spoza wykazu wyklucza wydatek z kosztów uzyskania
przychodu, więc pominięta faktura kosztuje podatek, a nie wygodę.

Sprawdzenie NIP woła WYŁĄCZNIE `uslugi.kontrahenci.sprawdz_i_zapisz_cache`
(przez `polecenia.sprawdz_kontrahenta`, ta sama kompozycja co kreator
faktur — zakres zadania: "nie dubluj tej kompozycji"). Wątek
interfejsu (ten moduł) NIGDY nie dotyka bazy — ten sam wzorzec co
pozostałe ekrany.

## Trzecia sekcja: „Rachunki i biała lista VAT"

Sekcja „Do zapłaty" wyżej jest WORKLISTĄ — pokazuje faktury, którym
BRAKUJE jeszcze sprawdzenia. Ta trzecia sekcja jest AUDYTEM — pokazuje,
co program już USTALIŁ o rachunkach kontrahentów, i to dla WSZYSTKICH
sprawdzonych par (nip, rachunek), nie tylko dla bieżącego miesiąca.
`uslugi.kontrahenci.wiersze_kontrahentow` i `historia_
weryfikacji_rachunku` (też) miały do dziś wyłącznie wołających
testowych — audyt znalazł ten sam wzorzec co przy `zmien_profil_
podatkowy` w: warstwa usług gotowa, GUI o niej nie wie.

`historia_weryfikacji_rachunku` ma znaczenie większe niż samo „ciekawe
dane": przy sporze z urzędem liczy się, czy rachunek był na białej
liście W DNIU ZAPŁATY, nie dziś — a to jest JEDYNE miejsce w programie,
gdzie ta informacja w ogóle żyje (`weryfikacja_rachunku`, migracja
0018, `data_sprawdzenia` na każdym wpisie).

Tabela tej sekcji jest CELOWO płaska — jeden wiersz na parę (kontrahent,
rachunek), nie kaskada „zaznacz kontrahenta -> zobacz jego rachunki".
Wybór ten sam, którego szuka `gui/README.md`, sekcja „Przemalowanie
widgetu zależnego od zaznaczenia": kaskada dwupoziomowa nie
jest tu potrzebna, więc jej nie budowałem — płaska tabela nie ma czego
przemalowywać poza włączeniem jednego przycisku.

Licznik „Biała lista VAT (okres)" nad sekcją „Do zapłaty" woła `uslugi.
kontrahenci.liczniki_bialej_listy` — funkcja udokumentowana jako
przeznaczona PRZEDE WSZYSTKIM dla kafla tego samego tytułu na ekranie
„VAT i JPK" (dziewięć stanów, w tym
awaria usługi zewnętrznej). To wywołanie NIE zamyka tamtego zadania —
jest tylko drugim, uzupełniającym odbiorcą tej samej funkcji odczytu,
bez zmiany jej kontraktu."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.model_kontrahenci import ModelKontrahenci
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kontrahenci.bialalista import WynikWeryfikacji
from eliczydlo.uslugi.kontrahenci import WierszKontrahenta, WpisWeryfikacji

#: Etykieta, nazwa ikony i token koloru dla każdego z czterech kafelków
#: KPI na górze ekranu — te same liczby, które program już liczy
#: (`_model.rowCount` i `liczniki_bialej_listy`), tylko wyniesione nad
#: tabele, tak jak makieta `ekran-18-kontrahenci.png` rysuje pasek
#: kafelków. Żadna z tych liczb nie jest wymyślona na potrzeby układu —
#: patrz `_odswiez_kafelek_liczby`/`_pokaz_liczniki`.
_KAFELEK_LISTA = ("Kontrahentów w kartotece", "kartoteki", styl.AKCENT)
_KAFELEK_SPRAWDZONE = ("Sprawdzone (biała lista, okres)", "sukces", styl.SUKCES)
_KAFELEK_OSTRZEZENIE = ("Ostrzeżenie (biała lista, okres)", "ostrzezenie", styl.OSTRZEZENIE)
_KAFELEK_NIESPRAWDZONE = ("Niesprawdzone (biała lista, okres)", "oczekuje", styl.TEKST_DRUGORZEDNY)


# Kafelek KPI współdzielony
# — ta klasa była tu prywatną kopią do zadania: kontrahenci,
#: rachunki_bankowe, profile_podatkowe i profile_ubezpieczeniowe miały
#: cztery identyczne kafelki, rozjeżdżające się przy pierwszej zmianie
#: rytmu (patrz docstring `KafelekLiczby` w `powloka.py`).

_POL_LISTA = "kontrahenci_lista"
_POL_SPRAWDZ = "kontrahenci_sprawdz"
_POL_DO_ZAPLATY = "kontrahenci_do_zaplaty"
_POL_SPRAWDZ_RACHUNEK = "kontrahenci_sprawdz_rachunek"
_POL_WIERSZE_KONTRAHENTOW = "kontrahenci_wiersze"
_POL_HISTORIA_RACHUNKU = "kontrahenci_historia_rachunku"
_POL_LICZNIKI = "kontrahenci_liczniki_bialej_listy"

_KOLUMNY_DO_ZAPLATY: tuple[str, ...] = (
    "Faktura",
    "Dostawca",
    "NIP",
    "Brutto",
    "Wystawiona",
)

#: Kolumna "Adres" (indeks 2) jest jedyną o nieprzewidywalnie długiej
#: treści; reszta dopasowuje szerokość do zawartości (ten sam wzorzec
#: naprawy nagłówków co pozostałe ekrany tabelaryczne).
_KOLUMNA_ROZCIAGANA = 2

_KOLUMNY_RACHUNKOW: tuple[str, ...] = (
    "NIP",
    "Nazwa",
    "Rachunek",
    "Biała lista VAT",
    "Data sprawdzenia",
)

#: `RachunekKontrahenta.stan` -> etykieta czytelna dla właściciela — te
#: same trzy wartości co `uslugi.bank.WierszRachunku.biala_lista_status`
#: świadomie powtórzone tu (patrz docstring `RachunekKontrahenta`).
_ETYKIETY_STANU_RACHUNKU: dict[str, str] = {
    "zweryfikowany": "Zweryfikowany",
    "poza_weryfikacja": "Poza wykazem",
    "niesprawdzony": "Niesprawdzony (błąd zapytania)",
}


def _etykieta_stanu_rachunku(stan: str) -> str:
    return _ETYKIETY_STANU_RACHUNKU.get(stan, stan)


def _owin(uklad: QHBoxLayout) -> QWidget:
    """Owija poziomy pasek kontrolek (pole + przycisk) w `QWidget`, żeby
    dało się go dodać do `Karta.dodaj`, która przyjmuje widżety, nie
    layouty — `Karta` sama jest jednym `QVBoxLayout` i nie ma metody
    przyjmującej `QLayout` bezpośrednio."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class EkranKontrahenci(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )

        self._naglowek = naglowek_ekranu("Kontrahenci")

        # Kafelki KPI (patrz `powloka.KafelekLiczby`) — cztery liczby,
        # które ten ekran i tak już liczy, wyniesione nad tabele tak jak
        # makieta `ekran-18-kontrahenci.png` rysuje pasek kafelków.
        self._kafelek_lista = KafelekLiczby(*_KAFELEK_LISTA)
        self._kafelek_sprawdzone = KafelekLiczby(*_KAFELEK_SPRAWDZONE)
        self._kafelek_ostrzezenie = KafelekLiczby(*_KAFELEK_OSTRZEZENIE)
        self._kafelek_niesprawdzone = KafelekLiczby(*_KAFELEK_NIESPRAWDZONE)

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        self._model = ModelKontrahenci()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            naglowek_tabeli.setSectionResizeMode(
                kolumna,
                QHeaderView.ResizeMode.Stretch
                if kolumna == _KOLUMNA_ROZCIAGANA
                else QHeaderView.ResizeMode.ResizeToContents,
            )

        self._pole_nip = QLineEdit()
        self._pole_nip.setPlaceholderText("NIP do sprawdzenia")
        self._przycisk_sprawdz = QPushButton("Sprawdź NIP")
        self._przycisk_sprawdz.setProperty("rola", "glowny")
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._pole_nip)
        pasek.addWidget(self._przycisk_sprawdz)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 6 (usługa zewnętrzna niedostępna, kontrakt 
        #:) — jedyny TRWAŁY ślad awarii białej listy MF, patrz
        #: `_ustaw_status_bialej_listy`. Puste na starcie: dopóki nikt nic
        #: nie sprawdzał, nie ma o czym ostrzegać.
        self._status_bialej_listy = QLabel()
        self._status_bialej_listy.setWordWrap(True)

        # Stan 3 —
        #: `TOKENS.json` (`empty_table_replaced_by_guidance`): pusta
        #: tabela kontrahentów sama w sobie nie mówi nic — może znaczyć
        #: „nikogo jeszcze nie sprawdzono" (stan 3) tak samo jak
        #: „ładowanie się nie powiodło" wyglądałoby identycznie bez
        #: wyjaśnienia. `_stos_lista` pokazuje `_tabela` albo
        #: `_pusty_stan` — nigdy oba naraz. Ten ekran nie ma filtra na tej
        #: tabeli, więc stanu 4 (pusty PO filtrze) tu nie ma — jedyna
        #: gałąź to „nic jeszcze".
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_lista = QStackedWidget()
        self._stos_lista.addWidget(self._tabela)
        self._stos_lista.addWidget(self._pusty_stan)

        #: Pozycje pokazane w tabeli „do zapłaty", w tej samej kolejności
        #: co wiersze — zaznaczenie wiersza musi dać dostęp do NIP-u i id
        #: faktury, a tych nie wolno odczytywać z powrotem z komórek.
        self._pozycje_do_zaplaty: list = []

        self._tabela_do_zaplaty = QTableWidget(0, len(_KOLUMNY_DO_ZAPLATY))
        self._tabela_do_zaplaty.setHorizontalHeaderLabels(_KOLUMNY_DO_ZAPLATY)
        zastosuj_wyglad_tabeli(self._tabela_do_zaplaty)
        self._tabela_do_zaplaty.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tabela_do_zaplaty.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self._werdykt_do_zaplaty = QLabel()
        self._werdykt_do_zaplaty.setWordWrap(True)

        self._pole_rachunek = QLineEdit()
        self._pole_rachunek.setPlaceholderText(
            "Numer rachunku z faktury (NRB — spacje wolno zostawić)"
        )
        self._przycisk_sprawdz_rachunek = QPushButton("Sprawdź rachunek")

        pasek_rachunku = QHBoxLayout()
        pasek_rachunku.addWidget(self._pole_rachunek)
        pasek_rachunku.addWidget(self._przycisk_sprawdz_rachunek)

        # ---: Rachunki i biała lista VAT ---
        self._etykieta_liczniki = QLabel()
        self._etykieta_liczniki.setWordWrap(True)

        #: Wiersze płaskie (kontrahent, rachunek) w TEJ SAMEJ kolejności
        #: co tabela — patrz docstring modułu, „Trzecia sekcja": zaznaczenie
        #: wiersza musi dać dostęp do (nip, rachunek), a tych nie wolno
        #: odczytywać z powrotem z komórek.
        self._wiersze_rachunkow: list[tuple[str, str, str]] = []
        self._tabela_rachunkow = QTableWidget(0, len(_KOLUMNY_RACHUNKOW))
        self._tabela_rachunkow.setHorizontalHeaderLabels(_KOLUMNY_RACHUNKOW)
        zastosuj_wyglad_tabeli(self._tabela_rachunkow)
        self._tabela_rachunkow.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tabela_rachunkow.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self._tabela_rachunkow.selectionModel().selectionChanged.connect(
            self._selekcja_rachunku_zmieniona
        )
        self._przycisk_historia_rachunku = QPushButton("Pokaż historię weryfikacji…")
        self._przycisk_historia_rachunku.setEnabled(False)
        self._werdykt_rachunkow = QLabel()
        self._werdykt_rachunkow.setWordWrap(True)

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_sprawdzone,
            self._kafelek_ostrzezenie,
            self._kafelek_niesprawdzone,
        ):
            kafelki.addWidget(kafelek)

        karta_lista = Karta("Kontrahenci")
        karta_lista.dodaj(_owin(pasek))
        karta_lista.dodaj(self._status_bialej_listy)
        karta_lista.dodaj(self._stos_lista)

        karta_do_zaplaty = Karta("Do zapłaty — rachunki do sprawdzenia")
        karta_do_zaplaty.dodaj(self._etykieta_liczniki)
        karta_do_zaplaty.dodaj(self._tabela_do_zaplaty)
        karta_do_zaplaty.dodaj(self._werdykt_do_zaplaty)
        karta_do_zaplaty.dodaj(_owin(pasek_rachunku))

        karta_rachunkow = Karta("Rachunki i biała lista VAT")
        karta_rachunkow.dodaj(self._tabela_rachunkow)
        karta_rachunkow.dodaj(self._werdykt_rachunkow)
        karta_rachunkow.dodaj(self._przycisk_historia_rachunku)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_lista)
        uklad_tresci.addWidget(karta_do_zaplaty)
        uklad_tresci.addWidget(karta_rachunkow)

        # Trzy karty ze swoimi tabelami razem przerastają wysokość okna
        # (`1180 × 820`, brama weryfikacyjna `wytyczne interfejsu`) —
        # ten sam powód i to samo lekarstwo co `screens/pulpit.py`: obszar
        # przewijania zamiast ucinania treści na dolnej krawędzi.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_sprawdz.clicked.connect(self._sprawdz_nip)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_sprawdz_rachunek.clicked.connect(self._sprawdz_rachunek)
        self._przycisk_historia_rachunku.clicked.connect(self._historia_rachunku)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_SPRAWDZ, self._blad)
        router.zarejestruj(_POL_DO_ZAPLATY, self._blad)
        router.zarejestruj(_POL_SPRAWDZ_RACHUNEK, self._blad)
        router.zarejestruj(_POL_WIERSZE_KONTRAHENTOW, self._blad)
        router.zarejestruj(_POL_HISTORIA_RACHUNKU, self._blad)
        router.zarejestruj(_POL_LICZNIKI, self._blad)

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_kontrahentow)
        self._kontekst.wyslij(
            self._watek,
            _POL_DO_ZAPLATY,
            polecenia.pobierz_faktury_do_sprawdzenia_rachunku,
            opis="Faktury od 15 000 zł czekające na sprawdzenie rachunku",
        )
        self._kontekst.wyslij(
            self._watek, _POL_WIERSZE_KONTRAHENTOW, polecenia.pobierz_wiersze_kontrahentow
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_LICZNIKI,
            polecenia.pobierz_liczniki_bialej_listy,
            okres=date.today().strftime("%Y-%m"),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści listy NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby dane
        poprzedniego.

        `_ustaw_do_zaplaty`/`_ustaw_rachunki` z PUSTĄ listą same
        w sobie wpisują zdanie „Brak faktur…"/„Żaden rachunek…" — trafna
        treść PO prawdziwym odświeżeniu, ale tu byłaby przedwczesnym,
        niezweryfikowanym twierdzeniem o NOWYM podmiocie (ten sam typ
        błędu co /: ekran ogłasza stan, zanim go sprawdził).
        Dlatego oba werdykty nadpisane na pusty tekst explicite, zamiast
        polegać na tym, co `_ustaw_*` ustawiłyby same — dokładnie tak,
        jak `EkranDokumenty._podmiot_zmieniony` czyści swoje etykiety do
        `""`, nie do gotowego zdania.

        Ten sam powód dotyczy `_status_bialej_listy` (stan 6): niedostępność
        MF stwierdzona dla POPRZEDNIEGO podmiotu nie jest prawdą o nowym —
        ekran jeszcze nic nie sprawdzał dla niego."""
        self._model.ustaw_wiersze(())
        self._ustaw_do_zaplaty(())
        self._werdykt_do_zaplaty.setText("")
        self._ustaw_rachunki(())
        self._werdykt_rachunkow.setText("")
        self._etykieta_liczniki.setText("")
        # Ten sam powód: przełączenie podmiotu pokazuje TABELĘ (pustą, bez
        # twierdzenia), nie `_pusty_stan` — ekran jeszcze nic nie sprawdził
        # dla nowego podmiotu, więc „Brak zapisanych kontrahentów" byłoby
        # przedwczesne (wzorzec z `ksiegi_dziennik.py::_podmiot_zmieniony`).
        self._stos_lista.setCurrentWidget(self._tabela)
        self._ustaw_status_bialej_listy(None)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_sprawdzone,
            self._kafelek_ostrzezenie,
            self._kafelek_niesprawdzone,
        ):
            kafelek.ustaw_nieznana()
        #: bez tego, zlecenie w locie w chwili przełączenia zostawia
        # `_przycisk_sprawdz`/`_przycisk_odswiez`/`_przycisk_sprawdz_
        # rachunek` wyłączone NA ZAWSZE — zaległa odpowiedź ginie w
        # `przyjmij` w `_wynik_gotowy`/`_blad`, nic już ich nie
        # odblokuje. `_ustaw_zajety(False)` też przelicza
        # `_przycisk_historia_rachunku` z zaznaczenia, ale to jest
        # nadmiarowe wobec `_ustaw_rachunki` wyżej (już wyłączony,
        # bo tabela jest pusta) — nieszkodliwe, nie osobno warte gałęzi.
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            if wynik:
                self._stos_lista.setCurrentWidget(self._tabela)
            else:
                self._pusty_stan.ustaw(
                    STAN_INFORMACJA,
                    "pusty-dokumenty",
                    naglowek="Brak zapisanych kontrahentów",
                    opis="Sprawdź NIP powyżej, żeby dodać pierwszego.",
                )
                self._stos_lista.setCurrentWidget(self._pusty_stan)
            self._kafelek_lista.ustaw(str(self._model.rowCount()))
        elif id_polecenia == _POL_DO_ZAPLATY:
            self._ustaw_do_zaplaty(wynik)
        elif id_polecenia == _POL_WIERSZE_KONTRAHENTOW:
            self._ustaw_rachunki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LICZNIKI:
            self._pokaz_liczniki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_SPRAWDZ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_sprawdzenia(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_SPRAWDZ_RACHUNEK:
            self._ustaw_zajety(False)
            self._pokaz_wynik_rachunku(wynik)
            self.odswiez()
        elif id_polecenia == _POL_HISTORIA_RACHUNKU:
            self._ustaw_zajety(False)
            self._pokaz_historie_rachunku(wynik)  # type: ignore[arg-type]

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia in (_POL_SPRAWDZ, _POL_SPRAWDZ_RACHUNEK, _POL_HISTORIA_RACHUNKU):
            self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_sprawdz.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._przycisk_sprawdz_rachunek.setEnabled(not zajety)
        # WYŁĄCZNIE `enabled`, nigdy przemalowanie `_tabela_rachunkow` —
        # patrz `gui/README.md`, sekcja „Przemalowanie widgetu zależnego
        # od zaznaczenia".
        if zajety:
            self._przycisk_historia_rachunku.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._przycisk_historia_rachunku.setEnabled(
                self._zaznaczony_rachunek() is not None
            )
            self._zaslona.ukryj()

    def _sprawdz_nip(self) -> None:
        nip = self._pole_nip.text().strip()
        if not nip:
            QMessageBox.warning(self, "Brak danych", "Podaj NIP przed sprawdzeniem.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ,
            polecenia.sprawdz_kontrahenta,
            nip,
            date.today(),
            opis=f"Sprawdzenie kontrahenta {nip} na białej liście VAT",
        )

    def _pokaz_wynik_sprawdzenia(self, wynik: WynikWeryfikacji) -> None:
        self._ustaw_status_bialej_listy(wynik.blad)
        if wynik.blad:
            # Stan 6, NIE stan 5 i NIE „nieznaleziony": usługa MF nie
            # odpowiedziała, więc program nie wie NIC o tym NIP-ie — ani
            # że figuruje, ani że nie figuruje. Dawny tekst wpisywał tu
            # "NIEZNALEZIONY", czyli twierdzenie, na które zapytanie w
            # ogóle nie odpowiedziało (patrz `_ustaw_status_bialej_listy`).
            tresc = f"NIP {wynik.nip}: NIE SPRAWDZONO — biała lista VAT jest niedostępna."
        elif wynik.znaleziony:
            tresc = (
                f"NIP {wynik.nip}: {wynik.nazwa} — status VAT: {wynik.status_vat} "
                f"(sprawdzono {wynik.data_sprawdzenia.isoformat()})"
            )
        else:
            tresc = f"NIP {wynik.nip}: NIEZNALEZIONY na białej liście VAT."
        for ostrzezenie in wynik.ostrzezenia:
            tresc += f"\nOSTRZEŻENIE: {ostrzezenie}"
        QMessageBox.information(self, "Wynik sprawdzenia", tresc)

    def _ustaw_status_bialej_listy(self, blad: str | None) -> None:
        """Stan 6 (usługa zewnętrzna niedostępna, kontrakt 
, punkt 2a): biała lista MF jest odpytywana
        WYŁĄCZNIE tu i w `_sprawdz_rachunek` (dwa różne adresy tego samego
        `wl-api.mf.gov.pl`) — żadne inne dane tego ekranu (lista kontrahentów
        z cache, „Do zapłaty", „Rachunki i biała lista VAT", historia
        weryfikacji) nie idą przez sieć, więc pozostają widoczne i aktualne
        NIEZALEŻNIE od tego, czy MF odpowiada. Ta etykieta jest jedynym
        TRWAŁYM śladem awarii — okno dialogowe z wynikiem znika po
        kliknięciu OK, a właściciel ma wiedzieć o niedostępności także PO
        jego zamknięciu, nie tylko w chwili, gdy je czyta.

        Przycisków sprawdzania CELOWO nie wyłączam na stałe po awarii:
        `kontrahenci.bialalista` (docstring modułu) ma zasadę „weryfikacja
        ma ostrzegać, nie blokować" — trwałe zablokowanie przycisku po
        jednej nieudanej próbie odebrałoby możliwość ponowienia w chwili,
        gdy usługa wróci, i byłoby dokładnie tym twardym stopem, którego
        moduł domenowy jawnie unika."""
        if blad:
            self._status_bialej_listy.setText(
                "Biała lista VAT (Ministerstwo Finansów) jest niedostępna: "
                f"{blad}\n"
                "Dane kontrahentów i rachunków widoczne niżej pochodzą z "
                "lokalnego zapisu i pozostają aktualne — nie zależą od tej usługi."
            )
        else:
            self._status_bialej_listy.setText("")

    def _ustaw_do_zaplaty(self, pozycje) -> None:
        self._pozycje_do_zaplaty = list(pozycje)
        self._tabela_do_zaplaty.setRowCount(len(self._pozycje_do_zaplaty))
        for nr, pozycja in enumerate(self._pozycje_do_zaplaty):
            komorki = (
                pozycja.numer_faktury,
                pozycja.sprzedawca_nazwa,
                pozycja.sprzedawca_nip,
                f"{formatuj_kwote(pozycja.brutto)} zł",
                pozycja.data_wystawienia,
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela_do_zaplaty.setItem(nr, kolumna, QTableWidgetItem(tekst))
        if not self._pozycje_do_zaplaty:
            self._werdykt_do_zaplaty.setText(
                "Brak faktur czekających na sprawdzenie rachunku."
            )
        else:
            self._werdykt_do_zaplaty.setText("")

    def _sprawdz_rachunek(self) -> None:
        wiersz = self._tabela_do_zaplaty.currentRow()
        if wiersz < 0 or wiersz >= len(self._pozycje_do_zaplaty):
            QMessageBox.warning(
                self,
                "Nie wybrano faktury",
                "Zaznacz fakturę z listy do zapłaty, zanim sprawdzisz rachunek.",
            )
            return
        rachunek = self._pole_rachunek.text().strip()
        if not rachunek:
            QMessageBox.warning(
                self,
                "Brak numeru rachunku",
                "Wpisz numer rachunku z faktury — wykaz odpowiada o KONKRETNY "
                "numer, na który ma iść przelew.",
            )
            return

        pozycja = self._pozycje_do_zaplaty[wiersz]
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ_RACHUNEK,
            polecenia.sprawdz_rachunek_dostawcy,
            pozycja.sprzedawca_nip,
            rachunek,
            faktura_zakupu_id=pozycja.faktura_zakupu_id,
            kwota=pozycja.brutto,
            opis=(
                "Sprawdzenie rachunku dostawcy przed zapłatą faktury "
                f"{pozycja.numer_faktury}"
            ),
        )

    def _pokaz_wynik_rachunku(self, wynik) -> None:
        """Komunikat idzie na ekran W CAŁOŚCI — niesie instrukcję ZAW-NR
        (siedem dni od zlecenia przelewu) i identyfikator zapytania, czyli
        jedyny dowód sprawdzenia, jaki zostanie za rok. Skrócenie go do
        „rachunek niepoprawny" zabrałoby właścicielowi i wykonalny krok, i
        dowód.

        `wynik.komunikat` (`kontrahenci.bialalista.WynikRachunku`) już
        rozróżnia trzy stany (`blad`/`przypisany=False`/`przypisany=True`)
        słowem — to jest stan 6 zaadresowany PRZEZ WARSTWĘ DOMENY, nie
        wymaga tu żadnej gałęzi. `_ustaw_status_bialej_listy` dokłada
        wyłącznie TRWAŁY ślad tej samej awarii — patrz jej docstring."""
        self._ustaw_status_bialej_listy(wynik.blad)
        QMessageBox.information(self, "Wynik sprawdzenia rachunku", wynik.komunikat)

    # ---: Rachunki i biała lista VAT ---

    def _ustaw_rachunki(self, wiersze: tuple[WierszKontrahenta, ...]) -> None:
        """`wiersze` to `tuple[WierszKontrahenta, ...]` — spłaszczane tu
        do jednego wiersza tabeli na parę (kontrahent, rachunek).
        Kontrahent bez ANI JEDNEGO sprawdzonego rachunku (`rachunki ==
        `) świadomie NIE dostaje wiersza-zaślepki — sekcja pokazuje to,
        co program już sprawdził, nie każdego kontrahenta z kartoteki
        (ograniczenie odnotowane, nie przeoczone)."""
        self._wiersze_rachunkow = [
            (kontrahent.nip, kontrahent.nazwa or "", rachunek.rachunek)
            for kontrahent in wiersze
            for rachunek in kontrahent.rachunki
        ]
        self._tabela_rachunkow.setRowCount(len(self._wiersze_rachunkow))
        indeks = 0
        for kontrahent in wiersze:
            for rachunek in kontrahent.rachunki:
                komorki = (
                    kontrahent.nip,
                    kontrahent.nazwa or "",
                    rachunek.rachunek,
                    _etykieta_stanu_rachunku(rachunek.stan),
                    rachunek.data_sprawdzenia,
                )
                for kolumna, tekst in enumerate(komorki):
                    self._tabela_rachunkow.setItem(indeks, kolumna, QTableWidgetItem(tekst))
                indeks += 1

        if not self._wiersze_rachunkow:
            self._werdykt_rachunkow.setText(
                "Żaden rachunek żadnego kontrahenta nie został jeszcze sprawdzony "
                "na białej liście VAT."
            )
        else:
            self._werdykt_rachunkow.setText("")
        # Zaznaczenie zawsze ginie po pełnej przebudowie (bez restauracji
        # po id) — świadomie: ta tabela nie steruje ŻADNĄ dalszą kaskadą
        # (patrz docstring modułu), jedyny skutek zaznaczenia to `enabled`
        # jednego przycisku, więc odtwarzanie go tu byłoby złożonością bez
        # pokrycia w ryzyku (patrz `gui/README.md`, „Przemalowanie widgetu
        # zależnego od zaznaczenia" — reguła dotyczy KASKAD, nie tego).
        self._selekcja_rachunku_zmieniona()

    def _pokaz_liczniki(self, liczniki: tuple[int, int, int]) -> None:
        sprawdzone, ostrzezenie, niesprawdzone = liczniki
        self._kafelek_sprawdzone.ustaw(str(sprawdzone))
        self._kafelek_ostrzezenie.ustaw(str(ostrzezenie))
        self._kafelek_niesprawdzone.ustaw(str(niesprawdzone))
        okres = date.today().strftime("%Y-%m")
        self._etykieta_liczniki.setText(
            f"Biała lista VAT ({okres}, faktury od progu ustawowego): "
            f"sprawdzone {sprawdzone}, ostrzeżenie {ostrzezenie}, "
            f"niesprawdzone {niesprawdzone}."
        )

    def _zaznaczony_rachunek(self) -> tuple[str, str, str] | None:
        indeksy = self._tabela_rachunkow.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        if wiersz >= len(self._wiersze_rachunkow):
            return None
        return self._wiersze_rachunkow[wiersz]

    def _selekcja_rachunku_zmieniona(self) -> None:
        self._przycisk_historia_rachunku.setEnabled(self._zaznaczony_rachunek() is not None)

    def _historia_rachunku(self) -> None:
        wybor = self._zaznaczony_rachunek()
        if wybor is None:
            return
        nip, _nazwa, rachunek = wybor
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_HISTORIA_RACHUNKU,
            polecenia.pobierz_historie_weryfikacji_rachunku,
            nip=nip,
            rachunek=rachunek,
        )

    def _pokaz_historie_rachunku(self, historia: tuple[WpisWeryfikacji, ...]) -> None:
        if not historia:
            QMessageBox.information(
                self, "Historia weryfikacji", "Brak wpisów historii dla tego rachunku."
            )
            return
        tresc = []
        for wpis in historia:
            if wpis.przypisany is None:
                stan = f"BŁĄD zapytania: {wpis.blad or 'nieznany'}"
            elif wpis.przypisany:
                stan = "w wykazie (zweryfikowany)"
            else:
                stan = "POZA wykazem"
            linia = f"{wpis.data_sprawdzenia}  {stan}"
            if wpis.request_id:
                linia += f"\n    request_id: {wpis.request_id}"
            tresc.append(linia)
        QMessageBox.information(self, "Historia weryfikacji", "\n\n".join(tresc))
