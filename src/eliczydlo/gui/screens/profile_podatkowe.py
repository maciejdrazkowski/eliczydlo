"""Ekran „Kartoteki > Profile podatkowe" .
Warstwa usług istniała
od dawna (`podatki.profil`), ale do dziś była
osiągalna wyłącznie z CLI (`podatki profil zapisz`/`zaplanuj-zmiane`/
`pokaz`/`historia`) — właściciel nie miał jak założyć profilu z okna.

## Dlaczego ten ekran istnieje osobno od bramki VAT 

Ekran „VAT i JPK" czyta TYLKO status VAT na dziś, jednym
poleceniem (`polecenia.pobierz_status_vat_biezacy`) — baner, nie
kartoteka. Ten ekran jest odwrotnością: pokazuje CAŁĄ historię profili
(`uslugi.podatki.dane_profili_podatkowych`) i jest jedynym miejscem w
programie, gdzie profil można ZAŁOŻYĆ albo ZAPLANOWAĆ jego zmianę.
Dopóki ten ekran nie istniał, `status_vat_biezacy`/`kod_urzedu_dla_
okresu` umiały czytać profil z pierwszeństwem nad `config.toml`,
ale tabela `profil_podatkowy` była zawsze pusta — sprawne i nieosiągalne
naraz.

## „Zaplanuj zmianę" to osobna czynność, nie tryb edycji

Najważniejsze wymaganie, takie samo jak przy CLI:
właściciel zmieniający formę
opodatkowania/VAT/urząd od nowego roku ma dostać ODDZIELNY przycisk
, NIE edycję zaznaczonego wiersza. Powód:
`uslugi.podatki.zaplanuj_zmiane_profilu` domyka bieżący otwarty okres
dniem POPRZEDZAJĄCYM nową datę i zakłada NOWY wiersz — historia z
datami zostaje nietknięta. Edycja w miejscu zniszczyłaby możliwość
odtworzenia, jaka forma obowiązywała np. w marcu. Dlatego `_ProfilDialog`
niżej, mimo że współdzieli układ pól między obiema akcjami,
nie wypełnia się danymi zaznaczonego profilu w „Dodaj profil” ani w „Zaplanuj zmianę”:
startuje pusty i bez daty domyślnej, bo datę wpisuje człowiek, a od niej zależy skutek profilu.
Wypełnia się wyłącznie w korekcie w miejscu (`korekta=`), żeby poprawka zmieniała tylko to, co błędne.

## Edycja i zmiana profilu

Korekta błędnie wpisanego profilu (przycisk „Popraw zaznaczony profil…”) to osobna czynność:
`uslugi.podatki.popraw_profil` zmienia dane zapisanego wiersza w miejscu, bez zmiany okresu i bez nowego
wpisu, i odmawia, gdy za okres są już złożone JPK albo zeznanie PIT. Nie ma wspólnego przycisku
„Edytuj”: zmiana od nowej daty idzie wyłącznie przez „Zaplanuj zmianę profilu”, a metoda kasowa
przez swój przycisk. Korekta przyjmuje ją tylko wtedy, gdy zapisanej jeszcze nie ma.

## Ostrzeżenie silnika — zawsze widoczne, nie tylko przy pustej liście

`DaneProfiliPodatkowych.ostrzezenie_silnika` (patrz
`uslugi/podatki.py::dane_profili_podatkowych`)
mówi, że silnik podatkowy (`podatki/obliczenia.py`, `podatki/
deklaracja.py`) dziś NIE czyta `forma_opodatkowania` z profilu — profil
jest kartoteką, silnik dalej liczy pod jeden zakodowany wariant. Ekran
pokazuje ten napis ZAWSZE, pod tabelą profili, niezależnie od tego, czy
lista jest pusta czy pełna — schowanie go tylko dlatego, że profile są,
byłoby cichym rozjazdem między kartoteką a obliczeniami."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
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
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    PanelSzczegolow,
    PustyStan,
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.podatki.maly_podatnik import KursMalego
from eliczydlo.podatki.zaliczki_sposob import PYTANIE_WCZESNIEJSZA_DZIALALNOSC, PodstawaUproszczona
from eliczydlo.podatki.profil import WYLACZENIA_ART113_UST13
from eliczydlo.podatki.urzedy import WpisUrzedu
from eliczydlo.uslugi.maly_podatnik import zdanie_kursu
from eliczydlo.uslugi.podatki import (
    DaneProfiliPodatkowych,
    ProfilPodatkowy,
    WpisHistorii,
    wylaczenia_art113_z_tekstu,
)
from eliczydlo.uslugi.zaliczki_sposob import zdanie_podstawy
from eliczydlo.place.zasilki import WARUNEK_ART_22
from eliczydlo.uslugi.zawieszenie import Zawieszenie

_POL_DANE = "profile_podatkowe_dane"
_POL_DODAJ = "profile_podatkowe_dodaj"
_POL_ZAPLANUJ = "profile_podatkowe_zaplanuj"
_POL_POPRAW = "profile_podatkowe_popraw"
_POL_HISTORIA = "profile_podatkowe_historia"
_POL_METODA = "profile_podatkowe_metoda_kasowa"
_POL_ZAWIESZENIE = "profile_podatkowe_zawieszenie"
_POL_USUN_ZAWIESZENIE = "profile_podatkowe_usun_zawieszenie"
_POL_WZNOW_ZAWIESZENIE = "profile_podatkowe_wznow_zawieszenie"
_POL_KURS = "profile_podatkowe_kurs_malego"
_POL_PODSTAWA = "profile_podatkowe_podstawa_uproszczona"
_POL_KURS_ODCZYT = "profile_podatkowe_kurs_odczyt"
_POL_PODSTAWA_ODCZYT = "profile_podatkowe_podstawa_odczyt"
_POL_PRZYCHOD = "profile_podatkowe_przychod_malego"
_POL_PRZYCHOD_ODCZYT = "profile_podatkowe_przychod_odczyt"
_POL_ZEROWA = "profile_podatkowe_zerowa_sprzedaz"
_POL_ZEROWA_COFNIJ = "profile_podatkowe_zerowa_sprzedaz_cofnij"
_POL_KASOWE_ZAWIESZENIA = "profile_podatkowe_kasowe_zawieszenia"
_POL_PODMIOT_POWIAZANY = "profile_podatkowe_podmiot_powiazany"
_POL_WPIS_KASOWY = "profile_podatkowe_wpis_kasowy"

_KOLUMNY = ("Bieżący", "Obowiązuje od", "Obowiązuje do", "Forma", "VAT", "JPK", "Urząd")
_KOLUMNY_ZAWIESZEN = ("Nr", "Od", "Do", "Podstawa", "Metoda kasowa (art. 14c)")
_ETYKIETY_KASOWE_ZAWIESZENIA: dict[bool | None, str] = {
    True: "tak",
    False: "nie",
    None: "brak odpowiedzi",
}

# Trzy zbiory zamknięte (CHECK migracji, te same wartości, które
#: CLI
#: przyjmuje jako `choices=[...]`) — (wartość zapisywana, etykieta w oknie).
def _formy_opodatkowania(dzis: date) -> tuple[tuple[str, str], ...]:
    liniowy = rejestr_regul.procent_tekst(rejestr_regul.PIT_LINIOWY_STAWKA, dzis)
    return (
        ("liniowy", f"Liniowy {liniowy}%"),
        ("skala", "Skala podatkowa"),
        ("ryczalt", "Ryczałt"),
    )
_STATUSY_VAT: tuple[tuple[str, str], ...] = (
    ("czynny", "Czynny"),
    ("zwolniony", "Zwolniony"),
    ("niezarejestrowany", "Niezarejestrowany"),
)
_CZESTOTLIWOSCI_JPK: tuple[tuple[str, str], ...] = (
    ("miesieczna", "Miesięczna"),
    ("kwartalna", "Kwartalna"),
)
# Sposób wpłat ryczałtu (art. 21 ust. 1 i 1a): pierwsza pozycja to reguła ustawy, więc domyślna.
_WPLATY_RYCZALTU: tuple[tuple[str, str], ...] = (
    ("miesieczna", "Miesięcznie (art. 21 ust. 1)"),
    ("kwartalna", "Kwartalnie (art. 21 ust. 1a i 1b)"),
)
# Odpowiedź o metodzie kasowej (art. 21 ust. 1 ustawy o VAT): zamknięty zbiór tak/nie.
_METODY_KASOWE: tuple[tuple[str, str], ...] = (
    ("tak", "Tak — metoda kasowa"),
    ("nie", "Nie"),
)
_SPOSOBY_ZALICZEK: tuple[tuple[str, str], ...] = (
    ("miesieczne", "Miesięczne (brak wyboru)"),
    ("kwartalne", "Kwartalne (mały podatnik albo nowy przedsiębiorca)"),
    ("uproszczone", "Uproszczone (1/12 z dochodu z zeznania)"),
)
_TAK_NIE: tuple[tuple[str, str], ...] = (("tak", "Tak"), ("nie", "Nie"))
# Podstawa powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–5 ustawy o VAT); kody jak w `podatki.profil`.
_PODSTAWY_PRZEJSCIA: tuple[tuple[str, str], ...] = (
    ("dobrowolny", "Dobrowolnie po 4 kwartałach (art. 99 ust. 4)"),
    ("prog_zal15", "Próg załącznika nr 15 (art. 99 ust. 3c)"),
    ("import_33a", "Import z art. 33a (art. 99 ust. 3d)"),
    ("brak_terminala", "Brak terminala płatniczego (art. 99 ust. 3e)"),
    ("limit_sprzedazy", "Przekroczenie progu sprzedaży (art. 99 ust. 5 i 6 pkt 2)"),
)


def _wypelnij_combo(combo: QComboBox, wartosci: tuple[tuple[str, str], ...]) -> None:
    for wartosc, etykieta in wartosci:
        combo.addItem(etykieta, userData=wartosc)


def _ustaw_wybor_startowy(combo: QComboBox, *, bez_zmian: bool) -> None:
    """Start bez wyboru. Przy zmianie profilu pierwsza pozycja to „bez zmian” z pustą wartością: usługa bierze wtedy
    wartość z zastępowanego profilu. Program nie zgaduje wartości, której człowiek nie wybrał."""
    if bez_zmian:
        combo.insertItem(0, "— bez zmian —", userData="")
        combo.setCurrentIndex(0)
    else:
        combo.setCurrentIndex(-1)


class _ProfilDialog(QDialog):
    """Formularz siedmiu pól obowiązkowych plus opcjonalny `nip_urzedu` i
    odpowiedź o wyłączenia z art. 113 ust. 13 (tylko przy zwolnieniu) — WSPÓLNY dla „+ Dodaj profil" i „Zaplanuj zmianę
    profilu", bo obie akcje zbierają dokładnie ten sam kształt danych i
    różnią się WYŁĄCZNIE adapterem, do którego trafia wynik (patrz
    `EkranProfilePodatkowe._dodaj_profil`/`_zaplanuj_zmiane`). Startuje pusty, chyba że podano `korekta`:
    wtedy pola mają wartości zapisanego profilu i nie ma pola daty
    (korekta w miejscu, `popraw_profil`)."""

    def __init__(
        self,
        tytul: str,
        tekst_info: str | None,
        wykaz_urzedow: tuple[WpisUrzedu, ...],
        parent: QWidget | None = None,
        *,
        zmiana: bool = False,
        korekta: ProfilPodatkowy | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._korekta = korekta
        # Zaplanowanie zmiany: forma, status VAT, JPK, urząd i jego dane mogą zostać „bez zmian”.
        self._bez_zmian = zmiana and korekta is None

        # Początek profilu nie ma daty domyślnej: dzisiejsza data zmieniłaby skutek profilu bez wpisu człowieka.
        self._obowiazuje_od = QLineEdit()
        self._obowiazuje_od.setPlaceholderText("RRRR-MM-DD")

        # Bez wstępnego wyboru: forma, status VAT i JPK to pola, które program nie zgaduje
        # (zaliczka PIT i składka zdrowotna zależą od nich). Ten sam kształt co w CLI, gdzie są wymagane.
        self._forma = QComboBox()
        _wypelnij_combo(self._forma, _formy_opodatkowania(date.today()))
        _ustaw_wybor_startowy(self._forma, bez_zmian=self._bez_zmian)

        self._status_vat = QComboBox()
        _wypelnij_combo(self._status_vat, _STATUSY_VAT)
        _ustaw_wybor_startowy(self._status_vat, bez_zmian=self._bez_zmian)

        self._czestotliwosc_jpk = QComboBox()
        _wypelnij_combo(self._czestotliwosc_jpk, _CZESTOTLIWOSCI_JPK)
        _ustaw_wybor_startowy(self._czestotliwosc_jpk, bez_zmian=self._bez_zmian)
        self._wplaty_ryczaltu = QComboBox()
        _wypelnij_combo(self._wplaty_ryczaltu, _WPLATY_RYCZALTU)

        # Bez wstępnego wyboru: odpowiedź o metodzie kasowej musi wpisać człowiek.
        self._metoda_kasowa = QComboBox()
        _wypelnij_combo(self._metoda_kasowa, _METODY_KASOWE)
        self._metoda_kasowa.setCurrentIndex(-1)
        self._zaliczki_sposob = QComboBox()
        _wypelnij_combo(self._zaliczki_sposob, _SPOSOBY_ZALICZEK)
        self._zaliczki_sposob.setCurrentIndex(-1)
        self._posrednik = QComboBox()
        _wypelnij_combo(self._posrednik, _TAK_NIE)
        self._posrednik.setCurrentIndex(-1)
        self._wczesniejsza_dzialalnosc = QComboBox()
        _wypelnij_combo(self._wczesniejsza_dzialalnosc, _TAK_NIE)
        self._wczesniejsza_dzialalnosc.setCurrentIndex(-1)
        # Podstawa powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–5 ustawy o VAT). Pole ma sens tylko
        # przy zaplanowaniu zmiany; w „Dodaj profil” zostaje puste i nie trafia do zapisu.
        self._podstawa_przejscia = QComboBox()
        self._podstawa_przejscia.addItem("— nie podano —", userData=None)
        _wypelnij_combo(self._podstawa_przejscia, _PODSTAWY_PRZEJSCIA)
        self._podstawa_przejscia.setCurrentIndex(0)
        if zmiana:
            # Przy zmianie profilu brak wyboru zostawia obecną odpowiedź.
            self._wplaty_ryczaltu.setCurrentIndex(-1)
            for pole in (
                self._wplaty_ryczaltu,
                self._zaliczki_sposob,
                self._posrednik,
                self._wczesniejsza_dzialalnosc,
            ):
                pole.setPlaceholderText("bez zmian")

        # Kod wybierany z WYKAZU (lista zamiast wpisywania), początkowo bez
        # wyboru: program nie ma prawa zgadywać urzędu (reguła „Program nie
        # zgaduje"), a odmowa pustego pola jest ta sama co po stronie CLI.
        self._kod_urzedu = QComboBox()
        self._nazwy_urzedow: dict[str, str] = {}
        for wpis in wykaz_urzedow:
            self._kod_urzedu.addItem(f"{wpis.kod} — {wpis.nazwa}", userData=wpis.kod)
            self._nazwy_urzedow[wpis.kod] = wpis.nazwa
        _ustaw_wybor_startowy(self._kod_urzedu, bez_zmian=self._bez_zmian)
        self._kod_urzedu.currentIndexChanged.connect(self._kod_urzedu_zmieniony)
        self._nazwa_urzedu = QLineEdit()
        self._adres_urzedu = QLineEdit()
        self._nip_urzedu = QLineEdit()
        self._nip_urzedu.setPlaceholderText("opcjonalnie")
        self._wylaczenia_art113 = QLineEdit()
        self._wylaczenia_art113.setPlaceholderText("brak albo kody po przecinku")
        self._wylaczenia_art113.setToolTip(
            "\n".join(f"{kod} — {opis}" for kod, opis in WYLACZENIA_ART113_UST13.items())
        )
        self._status_vat.currentIndexChanged.connect(self._odswiez_wylaczenia_art113)
        self._odswiez_wylaczenia_art113()

        uklad_formularza = QFormLayout()
        uklad_formularza.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        if korekta is None:
            uklad_formularza.addRow("Obowiązuje od:", self._obowiazuje_od)
        uklad_formularza.addRow("Forma opodatkowania:", self._forma)
        uklad_formularza.addRow("Status VAT:", self._status_vat)
        uklad_formularza.addRow("Częstotliwość JPK:", self._czestotliwosc_jpk)
        uklad_formularza.addRow("Wpłaty ryczałtu (art. 21 ust. 1 i 1a):", self._wplaty_ryczaltu)
        uklad_formularza.addRow("Metoda kasowa (art. 21, przy kwartalnym JPK):", self._metoda_kasowa)
        uklad_formularza.addRow("Sposób wpłacania zaliczek PIT:", self._zaliczki_sposob)
        uklad_formularza.addRow(
            napis_zawijany("Pośrednik, agent lub zleceniobiorca (art. 2 pkt 25 lit. b VAT, 45 000 euro):"), self._posrednik
        )
        # Pytanie ma ok. 260 znaków: etykieta zawija się w szerokości okna, zamiast rozciągać okno poza ekran.
        etykieta_wczesniejsza = QLabel(f"{PYTANIE_WCZESNIEJSZA_DZIALALNOSC}:")
        etykieta_wczesniejsza.setWordWrap(True)
        uklad_formularza.addRow(etykieta_wczesniejsza, self._wczesniejsza_dzialalnosc)
        if zmiana or korekta is not None:
            uklad_formularza.addRow("Podstawa przejścia (powrót z kwartalnych na miesięczne):", self._podstawa_przejscia)
        uklad_formularza.addRow("Kod urzędu skarbowego:", self._kod_urzedu)
        uklad_formularza.addRow("Nazwa urzędu:", self._nazwa_urzedu)
        uklad_formularza.addRow("Adres urzędu:", self._adres_urzedu)
        uklad_formularza.addRow("NIP urzędu:", self._nip_urzedu)
        uklad_formularza.addRow("Wyłączenia z art. 113 ust. 13:", self._wylaczenia_art113)
        # Wyczyszczenie NIP i odpowiedzi o wyłączenia to jawny wybór: pusty tekst zostawia zapisane
        # (w zmianie przejmuje je z zastępowanego profilu).
        self._wyczysc_nip: QCheckBox | None = None
        self._wyczysc_wylaczenia_art113: QCheckBox | None = None
        if zmiana or korekta is not None:
            self._wyczysc_nip = QCheckBox("Wyczyść NIP urzędu")
            self._wyczysc_wylaczenia_art113 = QCheckBox("Wyczyść odpowiedź o wyłączenia z art. 113 ust. 13")
            uklad_formularza.addRow(self._wyczysc_nip)
            uklad_formularza.addRow(self._wyczysc_wylaczenia_art113)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        if korekta is not None:
            self._wstaw_profil(korekta)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        if tekst_info:
            etykieta_info = QLabel(tekst_info)
            etykieta_info.setWordWrap(True)
            uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _wstaw_profil(self, profil: ProfilPodatkowy) -> None:
        """Tryb korekty: pola startują wartościami zapisanego profilu, żeby poprawka zmieniała tylko to, co błędne.
        Kod urzędu idzie przed nazwą, bo wybór kodu z wykazu wypełnia nazwę, gdy pole jest puste."""

        def ustaw(combo: QComboBox, wartosc: str | None) -> None:
            combo.setCurrentIndex(-1 if wartosc is None else combo.findData(wartosc))

        ustaw(self._forma, profil.forma_opodatkowania)
        ustaw(self._status_vat, profil.status_vat)
        ustaw(self._czestotliwosc_jpk, profil.czestotliwosc_jpk)
        ustaw(self._wplaty_ryczaltu, profil.wplaty_ryczaltu)
        ustaw(self._zaliczki_sposob, profil.zaliczki_sposob)
        ustaw(
            self._posrednik,
            None if profil.posrednik_art2pkt25b is None else ("tak" if profil.posrednik_art2pkt25b else "nie"),
        )
        ustaw(self._kod_urzedu, profil.kod_urzedu_skarbowego)
        self._nazwa_urzedu.setText(profil.nazwa_urzedu)
        self._adres_urzedu.setText(profil.adres_urzedu)
        self._nip_urzedu.setText(profil.nip_urzedu or "")
        self._wylaczenia_art113.setText(_tekst_wylaczen(profil.wylaczenia_art113))
        ustaw(
            self._metoda_kasowa,
            None if profil.metoda_kasowa is None else ("tak" if profil.metoda_kasowa else "nie"),
        )
        ustaw(
            self._wczesniejsza_dzialalnosc,
            None
            if profil.wczesniejsza_dzialalnosc is None
            else ("tak" if profil.wczesniejsza_dzialalnosc else "nie"),
        )

    def _sprobuj_zaakceptowac(self) -> None:
        # Dane urzędu są obowiązkowe przy zakładaniu profilu; przy zmianie pusty wybór to „bez zmian” (pusta wartość).
        # Walidacja tutaj jest
        # WYŁĄCZNIE „niepuste", ta sama reguła co po stronie CLI —
        # `uslugi.podatki.zapisz_profil_podatkowy` i tak by odmówiła
        # pustego napisu w bazie w sposób mniej czytelny niż komunikat
        # tutaj.
        brakujace = []
        # Data początku profilu nie ma wartości domyślnej, więc bez niej nie ma czego zapisać ani zaplanować.
        if self._korekta is None and not self._obowiazuje_od.text().strip():
            brakujace.append("obowiązuje od")
        if self._forma.currentData() is None:
            brakujace.append("forma opodatkowania")
        if self._status_vat.currentData() is None:
            brakujace.append("status VAT")
        if self._czestotliwosc_jpk.currentData() is None:
            brakujace.append("częstotliwość JPK")
        if not self.kod_urzedu_skarbowego() and not self._bez_zmian:
            brakujace.append("kod urzędu skarbowego")
        if not self._nazwa_urzedu.text().strip() and not self._bez_zmian:
            brakujace.append("nazwa urzędu")
        if not self._adres_urzedu.text().strip() and not self._bez_zmian:
            brakujace.append("adres urzędu")
        if self._korekta is None and self._czestotliwosc_jpk.currentData() == "kwartalna" and self._metoda_kasowa.currentData() is None:
            brakujace.append("metoda kasowa (art. 21, przy kwartalnym JPK)")
        if brakujace:
            QMessageBox.warning(
                self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + "."
            )
            return
        self.accept()

    def _kod_urzedu_zmieniony(self, wiersz: int) -> None:
        """Wybranie kodu wypełnia pole „Nazwa urzędu" oficjalną nazwą
        z wykazu — ale TYLKO gdy pole jest puste. Wpisana nazwa jest
        nadrzędna wobec wykazu (profil niesie też adres, którego wykaz nie
        ma; rozjazd kodu i nazwy pilnuje osobne ostrzeżenie w
        `uslugi.podatki`), więc nadpisanie tego, co właściciel napisał
        ręcznie, byłoby zgadywaniem za niego."""
        if wiersz < 0:
            return
        kod = str(self._kod_urzedu.itemData(wiersz))
        if kod and not self._nazwa_urzedu.text().strip():
            self._nazwa_urzedu.setText(self._nazwy_urzedow.get(kod, ""))

    def obowiazuje_od_tekst(self) -> str:
        return self._obowiazuje_od.text().strip()

    def forma_opodatkowania(self) -> str:
        return str(self._forma.currentData() or "")

    def status_vat(self) -> str:
        return str(self._status_vat.currentData() or "")

    def czestotliwosc_jpk(self) -> str:
        return str(self._czestotliwosc_jpk.currentData() or "")

    def wplaty_ryczaltu(self) -> str | None:
        wybor = self._wplaty_ryczaltu.currentData()
        return None if wybor is None else str(wybor)

    def zaliczki_sposob(self) -> str | None:
        # `None` = brak wyboru, czyli zaliczki miesięczne jak dotychczas.
        wybor = self._zaliczki_sposob.currentData()
        return None if wybor is None else str(wybor)

    def posrednik(self) -> bool | None:
        # `None` = brak odpowiedzi; limit 2 000 000 euro obowiązuje jak dotychczas.
        wybor = self._posrednik.currentData()
        return None if wybor is None else wybor == "tak"

    def wczesniejsza_dzialalnosc(self) -> bool | None:
        # `None` = brak odpowiedzi; bez niej zaliczki kwartalne w roku startu nie przysługują (poza małym podatnikiem).
        wybor = self._wczesniejsza_dzialalnosc.currentData()
        return None if wybor is None else wybor == "tak"

    def metoda_kasowa(self) -> bool | None:
        # `None` = brak wyboru; czy profil go wymaga, rozstrzyga usługa (kwartalny), nie okno.
        wybor = self._metoda_kasowa.currentData()
        return None if wybor is None else wybor == "tak"

    def kod_urzedu_skarbowego(self) -> str:
        kod = self._kod_urzedu.currentData()
        return str(kod) if kod else ""

    def nazwa_urzedu(self) -> str:
        return self._nazwa_urzedu.text().strip()

    def adres_urzedu(self) -> str:
        return self._adres_urzedu.text().strip()

    def nip_urzedu(self) -> str | None:
        tekst = self._nip_urzedu.text().strip()
        return tekst or None

    def _odswiez_wylaczenia_art113(self, *_: object) -> None:
        # Przepis wymaga odpowiedzi tylko przy zwolnieniu. Przy innym statusie pole jest
        # nieaktywne i nic nie wysyła, więc usługa nie dostaje odpowiedzi, o którą nikt nie pyta.
        self._wylaczenia_art113.setEnabled(self.status_vat() == "zwolniony")

    def podstawa_przejscia(self) -> str | None:
        # `None` = nie podano; czy podstawa jest potrzebna, rozstrzyga usługa (powrót przed 4 kwartałami).
        return self._podstawa_przejscia.currentData()

    def wylaczenia_art113(self) -> tuple[str, ...] | None:
        if not self._wylaczenia_art113.isEnabled():
            return None
        return wylaczenia_art113_z_tekstu(self._wylaczenia_art113.text())

    def wyczysc_nip(self) -> bool:
        return self._wyczysc_nip is not None and self._wyczysc_nip.isChecked()

    def wyczysc_wylaczenia_art113(self) -> bool:
        return self._wyczysc_wylaczenia_art113 is not None and self._wyczysc_wylaczenia_art113.isChecked()


def _tekst_wylaczen(wylaczenia: tuple[str, ...] | None) -> str:
    """Pole odpowiedzi o art. 113 ust. 13 z zapisanego profilu: `()` to zapisane „brak”, a `None` to pole puste.
    Przy zapisie pusty tekst znaczy brak odpowiedzi, więc „brak” musi wrócić do pola jako „brak”."""
    if wylaczenia is None:
        return ""
    return ",".join(wylaczenia) if wylaczenia else "brak"


def _etykieta_urzedu(profil: ProfilPodatkowy) -> str:
    return f"{profil.kod_urzedu_skarbowego} — {profil.nazwa_urzedu}"


def _etykieta(pozycje: tuple[tuple[str, str], ...], wartosc: str) -> str:
    """Polska nazwa wartości zapisanej w profilu; nieznana wartość zostaje bez zmian."""
    return dict(pozycje).get(wartosc, wartosc)


# Kafelek KPI współdzielony
#: — była tu prywatna kopia, patrz `screens/kontrahenci.py` dla tego
#: samego usunięcia i uzasadnienia.


def _owin(uklad: QLayout) -> QWidget:
    """Owija poziomy pasek kontrolek w `QWidget`, żeby dało się go dodać
    do `Karta.dodaj` — patrz `screens/kontrahenci._owin`, ten sam powód."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class _ZawieszenieDialog(QDialog):
    """Wpis okresu zawieszenia z CEIDG. Walidację robi `uslugi.zawieszenie` (minimum
    z rejestru, nakładanie, pracownik w umowie), więc dialog nie sprawdza dat sam."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zawieś działalność")
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD, puste = bezterminowo")
        self._podstawa = QLineEdit()
        self._podstawa.setPlaceholderText("np. numer wniosku CEIDG")
        self._urlopy = QLineEdit()
        self._urlopy.setPlaceholderText("nr umowy=rodzaj urlopu, np. 3=wychowawczy; puste, gdy nikogo nie ma w umowie")
        # Warunek z art. 22 ust. 2 stoi nad polami: pole urlopów bez niego nie mówi, po co jest.
        warunek = QLabel(WARUNEK_ART_22)
        warunek.setWordWrap(True)
        formularz = QFormLayout()
        formularz.addRow("Zawieszenie od", self._od)
        formularz.addRow("Zawieszenie do", self._do)
        formularz.addRow("Podstawa", self._podstawa)
        formularz.addRow("Urlopy pracowników (art. 22 ust. 2)", self._urlopy)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addWidget(warunek)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od(self) -> str:
        return self._od.text().strip()

    def do(self) -> str | None:
        return self._do.text().strip() or None

    def podstawa(self) -> str:
        return self._podstawa.text().strip()

    def urlopy(self) -> str:
        return self._urlopy.text().strip()


class EkranProfilePodatkowe(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self._pokaz
        )
        self._dane: DaneProfiliPodatkowych | None = None
        #: Rok ostatniego odczytu kursu albo podstawy: komunikat o braku wpisu musi podać, za który rok.
        self._rok_odczytu: int | None = None
        #: Rok ostatniego zlecenia zerowej sprzedaży VAT: odpowiedź nie niesie roku, a komunikat ma go podać.
        self._rok_zerowej: int = 0

        self._naglowek = naglowek_ekranu("Kartoteki — Profile podatkowe")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Kafelki KPI — cztery liczby, które ten ekran i tak już liczy z
        # `self._dane.profile` (patrz `_odswiez_kafelki`), wyniesione nad
        # tabelę.
        self._kafelek_lista = KafelekLiczby("Profili w kartotece", "kartoteki", styl.AKCENT)
        self._kafelek_biezacy = KafelekLiczby(
            "Bieżący profil ustawiony", "sukces", styl.SUKCES
        )
        self._kafelek_otwarte = KafelekLiczby(
            "Okresów otwartych", "oczekuje", styl.TEKST_DRUGORZEDNY
        )
        self._kafelek_zamkniete = KafelekLiczby(
            "Okresów zamkniętych", "info", styl.AKCENT_MOCNY
        )

        self._pole_na_dzien = QDateEdit(QDate.currentDate())
        self._pole_na_dzien.setCalendarPopup(True)
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_na_dzien = QHBoxLayout()
        pasek_na_dzien.addWidget(QLabel("Widok na dzień:"))
        pasek_na_dzien.addWidget(self._pole_na_dzien)
        pasek_na_dzien.addWidget(self._przycisk_pokaz)
        pasek_na_dzien.addStretch()

        self._tabela_profili = QTableWidget(0, len(_KOLUMNY))
        self._tabela_profili.setHorizontalHeaderLabels(_KOLUMNY)
        zastosuj_wyglad_tabeli(self._tabela_profili)
        self._tabela_profili.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        naglowek_profili = self._tabela_profili.horizontalHeader()
        naglowek_profili.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_profili.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self._tabela_profili.selectionModel().selectionChanged.connect(
            self._selekcja_zmieniona
        )

        self._tabela_zawieszen = QTableWidget(0, len(_KOLUMNY_ZAWIESZEN))
        self._tabela_zawieszen.setHorizontalHeaderLabels(_KOLUMNY_ZAWIESZEN)
        zastosuj_wyglad_tabeli(self._tabela_zawieszen)
        self._tabela_zawieszen.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tabela_zawieszen.selectionModel().selectionChanged.connect(
            self._zawieszenie_zaznaczone
        )
        self._zawieszenia_puste = QLabel("Brak wpisanych zawieszeń działalności.")
        self._zawieszenia_puste.setWordWrap(True)
        # Ani tabela, ani napis o braku nie mówią nic, dopóki dane nie przyjdą.
        self._tabela_zawieszen.setVisible(False)
        self._zawieszenia_puste.setVisible(False)

        # Stan pusty pokazuje `_pusty_stan` zamiast tabeli bez wierszy.
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_profile = QStackedWidget()
        self._stos_profile.addWidget(self._tabela_profili)
        self._stos_profile.addWidget(self._pusty_stan)

        # Ostrzeżenie silnika — ZAWSZE widoczne, patrz docstring modułu.
        self._etykieta_ostrzezenia = QLabel()
        self._etykieta_ostrzezenia.setWordWrap(True)

        # Panel „Szczegóły rekordu" (prawa kolumna) — te same pola co
        # kolumny tabeli, dla profilu
        # zaznaczonego w tej chwili. Placeholder, dopóki nic nie jest
        # zaznaczone (patrz `screens/rachunki_bankowe._ustaw_szczegoly`,
        # ten sam wzorzec).
        self._szczegoly_puste = QLabel(
            "Zaznacz profil w tabeli, aby zobaczyć jego szczegóły."
        )
        self._szczegoly_puste.setWordWrap(True)
        self._panel_szczegolow = PanelSzczegolow()
        self._panel_szczegolow.setVisible(False)

        self._przycisk_dodaj = QPushButton("+ Dodaj profil…")
        self._przycisk_dodaj.setProperty("rola", "glowny")
        self._przycisk_dodaj.clicked.connect(self._dodaj_profil)
        self._przycisk_zaplanuj = QPushButton("Zaplanuj zmianę profilu…")
        self._przycisk_zaplanuj.clicked.connect(self._zaplanuj_zmiane)
        self._przycisk_popraw = QPushButton("Popraw zaznaczony profil…")
        self._przycisk_popraw.setEnabled(False)
        self._przycisk_popraw.clicked.connect(self._popraw_profil)
        self._przycisk_historia = QPushButton("Pokaż pełną historię zmian…")
        self._przycisk_historia.setEnabled(False)
        self._przycisk_historia.clicked.connect(self._pokaz_historie)
        self._przycisk_metoda = QPushButton("Ustaw metodę kasową…")
        self._przycisk_metoda.setEnabled(False)
        self._przycisk_metoda.clicked.connect(self._ustaw_metode_kasowa)
        self._przycisk_zawieszenie = QPushButton("Zawieś działalność…")
        self._przycisk_zawieszenie.clicked.connect(self._zawies_dzialalnosc)
        self._przycisk_usun_zawieszenie = QPushButton("Usuń zaznaczony okres…")
        self._przycisk_usun_zawieszenie.setEnabled(False)
        self._przycisk_usun_zawieszenie.clicked.connect(self._usun_zawieszenie)
        self._przycisk_wznow_zawieszenie = QPushButton("Wznów zaznaczony okres…")
        self._przycisk_wznow_zawieszenie.setEnabled(False)
        self._przycisk_wznow_zawieszenie.clicked.connect(self._wznow_zawieszenie)
        self._przycisk_kurs = QPushButton("Kurs euro małego podatnika…")
        self._przycisk_kurs.clicked.connect(self._potwierdz_kurs)
        self._przycisk_podstawa = QPushButton("Podstawa zaliczek uproszczonych…")
        self._przycisk_podstawa.clicked.connect(self._zapisz_podstawe)
        self._przycisk_kurs_odczyt = QPushButton("Pokaż kurs euro…")
        self._przycisk_kurs_odczyt.clicked.connect(self._pokaz_kurs)
        self._przycisk_podstawa_odczyt = QPushButton("Pokaż podstawę zaliczek…")
        self._przycisk_podstawa_odczyt.clicked.connect(self._pokaz_podstawe)
        self._przycisk_przychod = QPushButton("Przychód małego podatnika…")
        self._przycisk_przychod.clicked.connect(self._zapisz_przychod)
        self._przycisk_przychod_odczyt = QPushButton("Pokaż przychód małego podatnika…")
        self._przycisk_przychod_odczyt.clicked.connect(self._pokaz_przychod)
        self._przycisk_kasowe_zawieszenia = QPushButton("Metoda kasowa okresu…")
        self._przycisk_kasowe_zawieszenia.clicked.connect(self._ustaw_kasowe_zawieszenia)
        self._przycisk_podmiot_powiazany = QPushButton("Podmiot powiązany kontrahenta…")
        self._przycisk_podmiot_powiazany.clicked.connect(self._ustaw_podmiot_powiazany)
        self._przycisk_wpis_kasowy = QPushButton("Metoda kasowa wpisu KPiR…")
        self._przycisk_wpis_kasowy.clicked.connect(self._ustaw_wpis_kasowy)
        self._przycisk_zerowa = QPushButton("Zerowa sprzedaż VAT za rok…")
        self._przycisk_zerowa.clicked.connect(self._potwierdz_zerowa_sprzedaz)
        self._przycisk_zerowa_cofnij = QPushButton("Cofnij zerową sprzedaż VAT…")
        self._przycisk_zerowa_cofnij.clicked.connect(self._cofnij_zerowa_sprzedaz)

        # Piętnaście przycisków z długimi napisami zawija się w kilka linii, zamiast żądać szerokości okna.
        pasek_akcji = RzadZawijany()
        pasek_akcji.addWidget(self._przycisk_dodaj)
        pasek_akcji.addWidget(self._przycisk_zaplanuj)
        pasek_akcji.addWidget(self._przycisk_popraw)
        pasek_akcji.addWidget(self._przycisk_historia)
        pasek_akcji.addWidget(self._przycisk_metoda)
        pasek_akcji.addWidget(self._przycisk_zawieszenie)
        pasek_akcji.addWidget(self._przycisk_kurs)
        pasek_akcji.addWidget(self._przycisk_podstawa)
        pasek_akcji.addWidget(self._przycisk_kurs_odczyt)
        pasek_akcji.addWidget(self._przycisk_podstawa_odczyt)
        pasek_akcji.addWidget(self._przycisk_przychod)
        pasek_akcji.addWidget(self._przycisk_przychod_odczyt)
        pasek_akcji.addWidget(self._przycisk_podmiot_powiazany)
        pasek_akcji.addWidget(self._przycisk_wpis_kasowy)
        pasek_akcji.addWidget(self._przycisk_zerowa)
        pasek_akcji.addWidget(self._przycisk_zerowa_cofnij)
        pasek_akcji.addStretch()

        pasek_zawieszenia = QHBoxLayout()
        pasek_zawieszenia.addWidget(self._przycisk_usun_zawieszenie)
        pasek_zawieszenia.addWidget(self._przycisk_wznow_zawieszenie)
        pasek_zawieszenia.addWidget(self._przycisk_kasowe_zawieszenia)
        pasek_zawieszenia.addStretch()

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_biezacy,
            self._kafelek_otwarte,
            self._kafelek_zamkniete,
        ):
            kafelki.addWidget(kafelek)

        karta_profile = Karta("Profile podatkowe")
        karta_profile.dodaj(_owin(pasek_na_dzien))
        karta_profile.dodaj(self._stos_profile)
        karta_profile.dodaj(self._etykieta_ostrzezenia)
        karta_profile.dodaj(_owin(pasek_akcji))

        karta_zawieszenia = Karta("Zawieszenie działalności")
        karta_zawieszenia.dodaj(self._tabela_zawieszen)
        karta_zawieszenia.dodaj(self._zawieszenia_puste)
        karta_zawieszenia.dodaj(_owin(pasek_zawieszenia))

        karta_szczegoly = Karta("Szczegóły rekordu")
        karta_szczegoly.dodaj(self._szczegoly_puste)
        karta_szczegoly.dodaj(self._panel_szczegolow)

        # Karty jedna POD drugą, nie obok siebie — patrz
        # `screens/rachunki_bankowe.py`, ten sam powód zmierzony na
        # zrzucie: siedem kolumn (`_KOLUMNY`) obok karty szczegółów (2:1)
        # ucinało nagłówki „Obowiązuje od"/„Obowiązuje do".
        wiersz_glowny = QVBoxLayout()
        wiersz_glowny.setSpacing(styl.ODSTEP_L)
        wiersz_glowny.addWidget(karta_profile)
        wiersz_glowny.addWidget(karta_zawieszenia)
        wiersz_glowny.addWidget(karta_szczegoly)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addLayout(wiersz_glowny)

        # Obszar przewijania — patrz `screens/kontrahenci.py`, ten sam
        # powód: karty i tabela razem mogą przerosnąć `1180 × 820`.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_DANE,
            _POL_DODAJ,
            _POL_ZAPLANUJ,
            _POL_POPRAW,
            _POL_HISTORIA,
            _POL_METODA,
            _POL_ZAWIESZENIE,
            _POL_USUN_ZAWIESZENIE,
            _POL_WZNOW_ZAWIESZENIE,
            _POL_KASOWE_ZAWIESZENIA,
            _POL_KURS_ODCZYT,
            _POL_PODSTAWA_ODCZYT,
            _POL_KURS,
            _POL_PODSTAWA,
            _POL_PRZYCHOD,
            _POL_PRZYCHOD_ODCZYT,
            _POL_PODMIOT_POWIAZANY,
            _POL_WPIS_KASOWY,
            _POL_ZEROWA,
            _POL_ZEROWA_COFNIJ,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po podłączeniu `connect`/rejestracji routera
        # wyżej — dokładnie ta sama kolejność, która naprawiła wyścig
        # opisany w (`gui/screens/vat_jpk.py`): wysłanie polecenia
        # PRZED podłączeniem sygnału ryzykuje, że szybka odpowiedź wątku
        # roboczego wyemituje w zero podłączonych słuchaczy.
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        na_dzien = self._pole_na_dzien.date().toString("yyyy-MM-dd")
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE,
            polecenia.pobierz_dane_profili_podatkowych,
            na_dzien=date.fromisoformat(na_dzien),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # ta metoda woła `_ustaw_stan_
        # przyciskow` niżej, NIE `_ustaw_zajety(False)` — zlecenie w
        # locie z opuszczonego podmiotu nigdy nie wróci na ten ekran
        # (`_kontekst.przyjmij` odrzuci je jako zaległe), więc bez
        # jawnego `ukryj` tutaj zasłona zostałaby stanem NA STAŁE.
        # Wzorzec: `bank.py::_podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._dane = None
        self._tabela_profili.setRowCount(0)
        self._tabela_zawieszen.setRowCount(0)
        self._tabela_zawieszen.setVisible(False)
        self._zawieszenia_puste.setVisible(False)
        # Przełączenie podmiotu pokazuje TABELĘ (pustą, bez twierdzenia),
        # nie `_pusty_stan` — ekran jeszcze nic nie sprawdził dla nowego
        # podmiotu (ten sam wzorzec co `kontrahenci.py::_podmiot_zmieniony`).
        self._stos_profile.setCurrentWidget(self._tabela_profili)
        self._etykieta_ostrzezenia.setText("")
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_biezacy,
            self._kafelek_otwarte,
            self._kafelek_zamkniete,
        ):
            kafelek.ustaw_nieznana()
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_DODAJ, _POL_ZAPLANUJ, _POL_POPRAW):
            self._ustaw_zajety(False)
            # Zmiany wylicza usługa: niesie je zaplanowanie i korekta, gdy przestawia formę roku. Okno pokazuje je razem z ostrzeżeniami.
            if wynik.ostrzezenia:  # type: ignore[attr-defined]
                QMessageBox.warning(
                    self,
                    "Profil zapisany — sprawdź ostrzeżenia",
                    "\n\n".join((*wynik.zmiany, *wynik.ostrzezenia)),  # type: ignore[attr-defined]
                )
            elif wynik.zmiany:  # type: ignore[attr-defined]
                QMessageBox.information(
                    self,
                    "Zaplanowano zmianę profilu",
                    "\n\n".join(wynik.zmiany),  # type: ignore[attr-defined]
                )
            self._pokaz()
        elif id_polecenia == _POL_HISTORIA:
            self._ustaw_zajety(False)
            self._pokaz_historie_wynik(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (
            _POL_METODA,
            _POL_ZAWIESZENIE,
            _POL_USUN_ZAWIESZENIE,
            _POL_WZNOW_ZAWIESZENIE,
            _POL_KASOWE_ZAWIESZENIA,
            _POL_PODMIOT_POWIAZANY,
            _POL_WPIS_KASOWY,
        ):
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_ZEROWA:
            self._ustaw_zajety(False)
            self._pokaz()
            QMessageBox.information(
                self,
                "Zerowa sprzedaż VAT",
                f"Zerowa sprzedaż VAT za {self._rok_zerowej} r. zapisana. Rozliczenie kwartalne liczy ją jako zero.",
            )
        elif id_polecenia == _POL_ZEROWA_COFNIJ:
            self._ustaw_zajety(False)
            self._pokaz()
            QMessageBox.information(
                self,
                "Zerowa sprzedaż VAT",
                f"Potwierdzenie zerowej sprzedaży za {self._rok_zerowej} r. cofnięte.",
            )
        elif id_polecenia == _POL_KURS:
            self._ustaw_zajety(False)
            assert isinstance(wynik, KursMalego)
            QMessageBox.information(
                self,
                "Kurs euro",
                f"Potwierdzono kurs euro na {wynik.rok} r.: {wynik.kurs} zł "
                f"(tabela {wynik.tabela}, dzień kursu {wynik.dzien_kursu.isoformat()}).",
            )
        elif id_polecenia == _POL_PODSTAWA:
            self._ustaw_zajety(False)
            assert isinstance(wynik, PodstawaUproszczona)
            QMessageBox.information(
                self,
                "Podstawa zaliczek uproszczonych",
                f"Zapisano podstawę zaliczek uproszczonych za {wynik.rok_podatkowy} r.",
            )
        elif id_polecenia == _POL_PRZYCHOD:
            self._ustaw_zajety(False)
            assert wynik is not None
            # Ten sam tekst co `maly-podatnik przychod zapisz` w CLI: do limitu wchodzi większa z kwot.
            kwota = format(wynik, "f").replace(".", ",")
            QMessageBox.information(
                self,
                "Przychód małego podatnika",
                f"Zapisano przychód wraz z należnym VAT: {kwota} zł (przy zwolnieniu z VAT bez VAT). "
                "Do limitu małego podatnika liczy się większa z kwot: ta i ewidencja.",
            )
        elif id_polecenia == _POL_PRZYCHOD_ODCZYT:
            self._ustaw_zajety(False)
            assert isinstance(wynik, str)
            QMessageBox.information(self, "Przychód małego podatnika", wynik)
        elif id_polecenia == _POL_KURS_ODCZYT:
            self._ustaw_zajety(False)
            assert self._rok_odczytu is not None and (wynik is None or isinstance(wynik, KursMalego))
            QMessageBox.information(self, "Kurs euro", zdanie_kursu(wynik, self._rok_odczytu))
        elif id_polecenia == _POL_PODSTAWA_ODCZYT:
            self._ustaw_zajety(False)
            assert self._rok_odczytu is not None and (wynik is None or isinstance(wynik, PodstawaUproszczona))
            QMessageBox.information(
                self,
                "Podstawa zaliczek uproszczonych",
                zdanie_podstawy(wynik, self._rok_odczytu),
            )

    def _pokaz_dane(self, dane: DaneProfiliPodatkowych) -> None:
        self._dane = dane
        self._tabela_profili.setRowCount(len(dane.profile))
        for wiersz, profil in enumerate(dane.profile):
            biezacy = "Bieżący" if profil.id == dane.biezacy_id else ""
            self._tabela_profili.setItem(wiersz, 0, QTableWidgetItem(biezacy))
            self._tabela_profili.setItem(
                wiersz, 1, QTableWidgetItem(profil.obowiazuje_od.isoformat())
            )
            self._tabela_profili.setItem(
                wiersz,
                2,
                QTableWidgetItem(
                    profil.obowiazuje_do.isoformat() if profil.obowiazuje_do else "nadal"
                ),
            )
            self._tabela_profili.setItem(wiersz, 3, QTableWidgetItem(profil.etykieta_formy))
            self._tabela_profili.setItem(
                wiersz, 4, QTableWidgetItem(_etykieta(_STATUSY_VAT, profil.status_vat))
            )
            self._tabela_profili.setItem(
                wiersz, 5, QTableWidgetItem(_etykieta(_CZESTOTLIWOSCI_JPK, profil.czestotliwosc_jpk))
            )
            self._tabela_profili.setItem(wiersz, 6, QTableWidgetItem(_etykieta_urzedu(profil)))

        if not dane.profile:
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Brak zapisanych profili podatkowych",
                opis=(
                    "Program nie zna formy opodatkowania ani statusu VAT i "
                    "odmówi wyliczenia zaliczki, dopóki nie dodasz profilu."
                ),
            )
            self._stos_profile.setCurrentWidget(self._pusty_stan)
        else:
            self._stos_profile.setCurrentWidget(self._tabela_profili)
        self._etykieta_ostrzezenia.setText(dane.ostrzezenie_silnika)
        self._pokaz_zawieszenia(dane)
        self._odswiez_kafelki(dane)
        self._selekcja_zmieniona()

    def _pokaz_zawieszenia(self, dane: DaneProfiliPodatkowych) -> None:
        self._tabela_zawieszen.setRowCount(len(dane.zawieszenia))
        for wiersz, z in enumerate(dane.zawieszenia):
            do_tekst = z.do.isoformat() if z.do else "odwołania"
            kasowe_tekst = _ETYKIETY_KASOWE_ZAWIESZENIA[z.przychody_kasowe]
            for kolumna, tekst in enumerate(
                (str(z.id), z.od.isoformat(), do_tekst, z.podstawa, kasowe_tekst)
            ):
                self._tabela_zawieszen.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._zawieszenia_puste.setVisible(not dane.zawieszenia)
        self._tabela_zawieszen.setVisible(bool(dane.zawieszenia))
        self._zawieszenie_zaznaczone()

    def _odswiez_kafelki(self, dane: DaneProfiliPodatkowych) -> None:
        otwarte = sum(1 for p in dane.profile if p.obowiazuje_do is None)
        self._kafelek_lista.ustaw(str(len(dane.profile)))
        self._kafelek_biezacy.ustaw("TAK" if dane.biezacy_id is not None else "BRAK")
        self._kafelek_otwarte.ustaw(str(otwarte))
        self._kafelek_zamkniete.ustaw(str(len(dane.profile) - otwarte))

    def _pokaz_historie_wynik(self, historia: tuple[WpisHistorii, ...]) -> None:
        if not historia:
            QMessageBox.information(
                self, "Historia profilu", "Brak wpisów historii dla tego profilu."
            )
            return
        tresc = []
        for wpis in historia:
            linia = f"{wpis.ts}  {wpis.operacja}"
            if wpis.dane_po:
                linia += f"\n    {wpis.dane_po}"
            tresc.append(linia)
        QMessageBox.information(self, "Historia profilu", "\n\n".join(tresc))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczony_profil(self) -> ProfilPodatkowy | None:
        if self._dane is None:
            return None
        indeksy = self._tabela_profili.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._dane.profile[wiersz] if wiersz < len(self._dane.profile) else None

    def _zaznaczone_zawieszenie(self) -> Zawieszenie | None:
        if self._dane is None:
            return None
        indeksy = self._tabela_zawieszen.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._dane.zawieszenia[wiersz] if wiersz < len(self._dane.zawieszenia) else None

    def _zawieszenie_zaznaczone(self, *_: object) -> None:
        zaznaczone = self._zaznaczone_zawieszenie() is not None
        self._przycisk_usun_zawieszenie.setEnabled(zaznaczone)
        self._przycisk_wznow_zawieszenie.setEnabled(zaznaczone)
        self._przycisk_kasowe_zawieszenia.setEnabled(zaznaczone)

    def _selekcja_zmieniona(self) -> None:
        profil = self._zaznaczony_profil()
        self._ustaw_szczegoly(profil)
        self._przycisk_historia.setEnabled(profil is not None)
        self._przycisk_metoda.setEnabled(profil is not None)
        self._przycisk_popraw.setEnabled(profil is not None)

    def _ustaw_szczegoly(self, profil: ProfilPodatkowy | None) -> None:
        """Panel „Szczegóły rekordu" — patrz
        `screens/rachunki_bankowe._ustaw_szczegoly`, ten sam wzorzec."""
        if profil is None or self._dane is None:
            self._panel_szczegolow.setVisible(False)
            self._szczegoly_puste.setVisible(True)
            return
        biezacy = "Tak" if profil.id == self._dane.biezacy_id else "Nie"
        self._panel_szczegolow.ustaw(
            (
                ("Bieżący", biezacy),
                ("Obowiązuje od", profil.obowiazuje_od.isoformat()),
                (
                    "Obowiązuje do",
                    profil.obowiazuje_do.isoformat() if profil.obowiazuje_do else "nadal",
                ),
                ("Forma opodatkowania", profil.etykieta_formy),
                ("Status VAT", _etykieta(_STATUSY_VAT, profil.status_vat)),
                ("Częstotliwość JPK", _etykieta(_CZESTOTLIWOSCI_JPK, profil.czestotliwosc_jpk)),
                ("Wpłaty ryczałtu", "kwartalne" if profil.wplaty_ryczaltu == "kwartalna" else "miesięczne"),
                ("Metoda kasowa (art. 21)", podatki_profil.etykieta_metody_kasowej(profil.metoda_kasowa)),
                ("Urząd skarbowy", _etykieta_urzedu(profil)),
            )
        )
        self._szczegoly_puste.setVisible(False)
        self._panel_szczegolow.setVisible(True)

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_na_dzien.setEnabled(not zajety)
        self._przycisk_dodaj.setEnabled(not zajety)
        self._przycisk_zaplanuj.setEnabled(not zajety)
        self._przycisk_popraw.setEnabled(not zajety)
        self._przycisk_metoda.setEnabled(not zajety)
        self._przycisk_zawieszenie.setEnabled(not zajety)
        self._przycisk_podmiot_powiazany.setEnabled(not zajety)
        self._przycisk_wpis_kasowy.setEnabled(not zajety)
        self._przycisk_usun_zawieszenie.setEnabled(
            not zajety and self._zaznaczone_zawieszenie() is not None
        )
        self._przycisk_wznow_zawieszenie.setEnabled(
            not zajety and self._zaznaczone_zawieszenie() is not None
        )
        self._przycisk_kurs.setEnabled(not zajety)
        self._przycisk_podstawa.setEnabled(not zajety)
        self._przycisk_kurs_odczyt.setEnabled(not zajety)
        self._przycisk_podstawa_odczyt.setEnabled(not zajety)
        self._przycisk_przychod.setEnabled(not zajety)
        self._przycisk_przychod_odczyt.setEnabled(not zajety)
        self._przycisk_zerowa.setEnabled(not zajety)
        self._przycisk_zerowa_cofnij.setEnabled(not zajety)
        self._przycisk_kasowe_zawieszenia.setEnabled(
            not zajety and self._zaznaczone_zawieszenie() is not None
        )
        if zajety:
            self._przycisk_historia.setEnabled(False)
        else:
            self._selekcja_zmieniona()

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _dodaj_profil(self) -> None:
        dialog = _ProfilDialog(
            "Dodaj profil podatkowy",
            None,
            podatki_urzedy.wykaz_dla(self._cfg),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.zapisz_profil_podatkowy,
            opis=f"Założenie profilu podatkowego od {dialog.obowiazuje_od_tekst()}.",
            obowiazuje_od_tekst=dialog.obowiazuje_od_tekst(),
            forma_opodatkowania=dialog.forma_opodatkowania(),
            status_vat=dialog.status_vat(),
            czestotliwosc_jpk=dialog.czestotliwosc_jpk(),
            kod_urzedu_skarbowego=dialog.kod_urzedu_skarbowego(),
            nazwa_urzedu=dialog.nazwa_urzedu(),
            adres_urzedu=dialog.adres_urzedu(),
            nip_urzedu=dialog.nip_urzedu(),
            wylaczenia_art113=dialog.wylaczenia_art113(),
            metoda_kasowa=dialog.metoda_kasowa(),
            wplaty_ryczaltu=dialog.wplaty_ryczaltu() or "miesieczna",
            zaliczki_sposob=dialog.zaliczki_sposob(),
            posrednik_art2pkt25b=dialog.posrednik(),
            wczesniejsza_dzialalnosc=dialog.wczesniejsza_dzialalnosc(),
        )

    def _zawies_dzialalnosc(self) -> None:
        dialog = _ZawieszenieDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAWIESZENIE,
            polecenia.zapisz_zawieszenie,
            opis=f"Zawieszenie działalności od {dialog.od()}.",
            od_tekst=dialog.od(),
            do_tekst=dialog.do(),
            podstawa=dialog.podstawa(),
            urlopy_tekst=dialog.urlopy(),
        )

    def _usun_zawieszenie(self) -> None:
        # Usunięcie okresu kasuje też odpowiedź o metodzie kasowej z tego okresu, więc idzie po potwierdzeniu.
        zawieszenie = self._zaznaczone_zawieszenie()
        if zawieszenie is None:
            return
        do_tekst = zawieszenie.do.isoformat() if zawieszenie.do else "bezterminowo"
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie zawieszenia",
            f"Usunąć okres zawieszenia nr {zawieszenie.id} (od {zawieszenie.od.isoformat()} do {do_tekst})? "
            "Razem z nim znika odpowiedź o metodzie kasowej z tego okresu. Zapis zostaje w dzienniku zdarzeń.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_ZAWIESZENIE,
            polecenia.usun_zawieszenie,
            opis=f"Usunięcie zawieszenia nr {zawieszenie.id}.",
            zawieszenie_id=zawieszenie.id,
        )

    def _wznow_zawieszenie(self) -> None:
        # Wznowienie kończy okres dzień przed datą wpisaną przez człowieka; ta sama funkcja co CLI
        # `podatki zawieszenie wznow` i strona. Program nie zgaduje daty wznowienia.
        zawieszenie = self._zaznaczone_zawieszenie()
        if zawieszenie is None:
            return
        data, ok = QInputDialog.getText(
            self,
            "Wznowienie działalności",
            "Pierwszy dzień wykonywania działalności, RRRR-MM-DD. Okres kończy się dzień przed nim.",
        )
        if not ok or not data.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WZNOW_ZAWIESZENIE,
            polecenia.wznow_zawieszenie,
            opis=f"Wznowienie działalności w zawieszeniu nr {zawieszenie.id}.",
            zawieszenie_id=zawieszenie.id,
            data_wznowienia_tekst=data.strip(),
        )

    def _ustaw_kasowe_zawieszenia(self) -> None:
        # Odpowiedź na pytanie z art. 14c PIT dla okresu zawieszenia. Od niej zależy roczna
        # podstawa składki; ta sama funkcja co CLI `podatki zawieszenie ustaw-kasowe` i strona.
        zawieszenie = self._zaznaczone_zawieszenie()
        if zawieszenie is None:
            return
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Metoda kasowa w okresie zawieszenia")
        pytanie.setText(
            f"Okres nr {zawieszenie.id} (od {zawieszenie.od.isoformat()}): czy przychody i "
            "koszty z tego okresu są rozliczane metodą kasową (art. 14c i art. 22 ust. 4a–4b ustawy o PIT)? "
            "Tak: zostają w podstawie składki. Nie: wyłączone z podstawy."
        )
        przycisk_tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_tak:
            wartosc = True
        elif pytanie.clickedButton() is przycisk_nie:
            wartosc = False
        else:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KASOWE_ZAWIESZENIA,
            polecenia.ustaw_przychody_kasowe_zawieszenia,
            opis=(
                f"Metoda kasowa w okresie zawieszenia nr {zawieszenie.id}: "
                f"{'tak' if wartosc else 'nie'}."
            ),
            zawieszenie_id=zawieszenie.id,
            kasowe=wartosc,
        )

    def _ustaw_podmiot_powiazany(self) -> None:
        # Odpowiedź o powiązaniu kontrahenta (art. 23m ust. 1 pkt 4 PIT). Od niej zależy, czy jego
        # przychody z metody kasowej zostają w podstawie składki; ta sama funkcja co CLI i strona.
        identyfikator, ok = QInputDialog.getText(
            self,
            "Podmiot powiązany kontrahenta",
            "Kontrahent: kod kraju i NIP tak jak w KPiR, np. PL1234567890",
        )
        if not ok or not identyfikator.strip():
            return
        kontrahent = identyfikator.strip().upper()
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Podmiot powiązany kontrahenta")
        pytanie.setText(
            f"Czy kontrahent {kontrahent} jest podmiotem powiązanym (art. 23m ust. 1 pkt 4 ustawy o PIT)? "
            "Tak: jego przychody nie są z metody kasowej. Nie: są."
        )
        przycisk_tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_tak:
            wartosc = True
        elif pytanie.clickedButton() is przycisk_nie:
            wartosc = False
        else:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODMIOT_POWIAZANY,
            polecenia.ustaw_podmiot_powiazany_kontrahenta,
            opis=f"Podmiot powiązany kontrahenta {kontrahent}: {'tak' if wartosc else 'nie'}.",
            identyfikator=kontrahent,
            podmiot_powiazany=wartosc,
        )

    def _ustaw_wpis_kasowy(self) -> None:
        # Odpowiedź o metodzie kasowej dla jednego wpisu KPiR w zawieszeniu (korekta albo faktura zaliczkowa,
        # której seria nie mówi o metodzie). Ta sama funkcja co CLI `podatki zawieszenie wpis-kasowy` i strona.
        numer, ok = QInputDialog.getText(
            self,
            "Metoda kasowa wpisu KPiR",
            "Numer wpisu KPiR z komunikatu o odmowie, np. 12",
        )
        if not ok or not numer.strip():
            return
        if not numer.strip().isdigit():
            QMessageBox.warning(self, "Metoda kasowa wpisu KPiR", "Numer wpisu KPiR to liczba, np. 12.")
            return
        wpis = int(numer.strip())
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Metoda kasowa wpisu KPiR")
        pytanie.setText(
            f"Czy wpis KPiR nr {wpis} (korekta albo faktura zaliczkowa w okresie zawieszenia) jest z metody "
            "kasowej (art. 14c PIT)? Tak: zostaje w podstawie składki. Nie: wychodzi z podstawy."
        )
        przycisk_tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_tak:
            wartosc = True
        elif pytanie.clickedButton() is przycisk_nie:
            wartosc = False
        else:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPIS_KASOWY,
            polecenia.ustaw_wpis_kasowy_zawieszenia,
            opis=f"Zapisano metodę kasową wpisu KPiR nr {wpis}: {'tak' if wartosc else 'nie'}.",
            kpir_wpis_id=wpis,
            kasowy=wartosc,
        )

    def _zaplanuj_zmiane(self) -> None:
        # Osobna akcja, osobny adapter (`zaplanuj_zmiane_profilu_
        # podatkowego`) — NIGDY `zapisz_profil_podatkowy` pod inną
        # etykietą. Patrz docstring modułu, sekcja „Zaplanuj zmianę to
        # osobna czynność".
        dialog = _ProfilDialog(
            "Zaplanuj zmianę profilu podatkowego",
            "Zmiana ma skutek od wybranej daty. Data wsteczna przelicza od tej daty rozliczenia, "
            "także miesiące, za które nie złożono pliku. Po złożonym zeznaniu rocznym program odmawia "
            "zmiany. Po złożonym JPK odmawia zmiany statusu VAT, częstotliwości, urzędu i pozostałych "
            "danych, a sama zmiana formy albo sposobu zaliczek przechodzi. Po złożonej DRA zmiana formy "
            "wymaga korekty DRA.",
            podatki_urzedy.wykaz_dla(self._cfg),
            parent=self,
            zmiana=True,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLANUJ,
            polecenia.zaplanuj_zmiane_profilu_podatkowego,
            opis=f"Zaplanowanie zmiany profilu podatkowego od {dialog.obowiazuje_od_tekst()}.",
            obowiazuje_od_tekst=dialog.obowiazuje_od_tekst(),
            forma_opodatkowania=dialog.forma_opodatkowania() or None,
            status_vat=dialog.status_vat() or None,
            czestotliwosc_jpk=dialog.czestotliwosc_jpk() or None,
            kod_urzedu_skarbowego=dialog.kod_urzedu_skarbowego() or None,
            nazwa_urzedu=dialog.nazwa_urzedu() or None,
            adres_urzedu=dialog.adres_urzedu() or None,
            nip_urzedu=dialog.nip_urzedu(),
            wyczysc_nip=dialog.wyczysc_nip(),
            wylaczenia_art113=dialog.wylaczenia_art113(),
            wyczysc_wylaczenia_art113=dialog.wyczysc_wylaczenia_art113(),
            metoda_kasowa=dialog.metoda_kasowa(),
            wplaty_ryczaltu=dialog.wplaty_ryczaltu(),
            zaliczki_sposob=dialog.zaliczki_sposob(),
            posrednik_art2pkt25b=dialog.posrednik(),
            wczesniejsza_dzialalnosc=dialog.wczesniejsza_dzialalnosc(),
            podstawa_przejscia=dialog.podstawa_przejscia(),
        )

    def _popraw_profil(self) -> None:
        # Korekta zapisanego profilu w miejscu: ta sama funkcja co CLI `podatki profil popraw` i strona.
        profil = self._zaznaczony_profil()
        if profil is None:
            return
        dialog = _ProfilDialog(
            f"Popraw profil podatkowy nr {profil.id}",
            "Korekta zmienia zapisany profil w miejscu: ten sam numer i ten sam okres. Odmowa, gdy za okres "
            "profilu jest już złożony JPK albo zeznanie PIT. Sama odpowiedź o wcześniejszej działalności "
            "przechodzi także po złożeniu, bo nie zmienia złożonego pliku. Zmiana od nowej daty to „Zaplanuj zmianę profilu”.",
            podatki_urzedy.wykaz_dla(self._cfg),
            parent=self,
            zmiana=True,
            korekta=profil,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW,
            polecenia.popraw_profil_podatkowy,
            opis=f"Poprawienie profilu podatkowego nr {profil.id}.",
            profil_id=profil.id,
            forma_opodatkowania=dialog.forma_opodatkowania() or None,
            status_vat=dialog.status_vat() or None,
            czestotliwosc_jpk=dialog.czestotliwosc_jpk() or None,
            kod_urzedu_skarbowego=dialog.kod_urzedu_skarbowego() or None,
            nazwa_urzedu=dialog.nazwa_urzedu() or None,
            adres_urzedu=dialog.adres_urzedu() or None,
            nip_urzedu=dialog.nip_urzedu(),
            wyczysc_nip=dialog.wyczysc_nip(),
            wylaczenia_art113=dialog.wylaczenia_art113(),
            wyczysc_wylaczenia_art113=dialog.wyczysc_wylaczenia_art113(),
            metoda_kasowa=dialog.metoda_kasowa(),
            wplaty_ryczaltu=dialog.wplaty_ryczaltu(),
            zaliczki_sposob=dialog.zaliczki_sposob(),
            posrednik_art2pkt25b=dialog.posrednik(),
            wczesniejsza_dzialalnosc=dialog.wczesniejsza_dzialalnosc(),
            podstawa_przejscia=dialog.podstawa_przejscia(),
        )

    def _potwierdz_kurs(self) -> None:
        # Kurs NBP wpisuje człowiek na żądanie; ta sama funkcja co `maly-podatnik kurs zapisz` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Kurs euro małego podatnika", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.potwierdz_kurs_malego_podatnika,
            opis=f"Kurs euro dla małego podatnika na {rok}.",
            rok=rok,
        )

    def _pokaz_kurs(self) -> None:
        # Odczyt zapisanego kursu: czysty odczyt bez sieci, ta sama funkcja co CLI `maly-podatnik` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Kurs euro małego podatnika", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_odczytu = rok
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_KURS_ODCZYT, polecenia.kurs_malego_podatnika, rok=rok)

    def _pokaz_podstawe(self) -> None:
        # Odczyt wpisanej podstawy zaliczek uproszczonych; ta sama funkcja co CLI i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Podstawa zaliczek uproszczonych", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_odczytu = rok
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_PODSTAWA_ODCZYT, polecenia.podstawa_zaliczek_uproszczonych, rok=rok
        )

    def _zapisz_podstawe(self) -> None:
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Podstawa zaliczek uproszczonych", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        dochod_r1, ok_r1 = QInputDialog.getText(
            self, "Podstawa zaliczek uproszczonych", f"Dochód z zeznania złożonego w {rok - 1} (za {rok - 2}) (zł):"
        )
        if not ok_r1:
            return
        dochod_r2, ok_r2 = QInputDialog.getText(
            self,
            "Podstawa zaliczek uproszczonych",
            f"Dochód z zeznania złożonego w {rok - 2} (za {rok - 3}) (zł), puste gdy nie dotyczy:",
        )
        if not ok_r2:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSTAWA,
            polecenia.zapisz_podstawe_zaliczek_uproszczonych,
            opis=f"Podstawa zaliczek uproszczonych za {rok}.",
            rok=rok,
            dochod_r1=dochod_r1 or None,
            dochod_r2=dochod_r2 or None,
        )

    def _pokaz_przychod(self) -> None:
        # Odczyt przychodu roku do limitu: kwota, jej źródło i obie wartości; ta sama funkcja co CLI i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self,
            "Przychód małego podatnika",
            "Rok przychodu (rok przed rokiem zaliczek):",
            date.today().year - 1,
            2000,
            2100,
        )
        if not zatwierdzono:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_PRZYCHOD_ODCZYT, polecenia.przychod_malego_podatnika_zdaniem, rok=rok
        )

    def _zapisz_przychod(self) -> None:
        # Przychód roku poprzedniego wpisuje człowiek, gdy program nie ma ewidencji za ten rok; ta sama funkcja co CLI i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self,
            "Przychód małego podatnika",
            "Rok przychodu (rok przed rokiem zaliczek):",
            date.today().year - 1,
            2000,
            2100,
        )
        if not zatwierdzono:
            return
        kwota, ok = QInputDialog.getText(
            self,
            "Przychód małego podatnika",
            f"Przychód za {rok} r. wraz z należnym VAT (zł; przy zwolnieniu z VAT bez VAT):",
        )
        if not ok:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYCHOD,
            polecenia.zapisz_przychod_roku_malego_podatnika,
            opis=f"Przychód za {rok} r. dla małego podatnika.",
            rok=rok,
            kwota=kwota,
        )

    def _potwierdz_zerowa_sprzedaz(self) -> None:
        # Zerowa sprzedaż wpisuje człowiek; ta sama funkcja co `maly-podatnik zerowa-sprzedaz potwierdz` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Zerowa sprzedaż VAT", "Rok, za który sprzedaż była zerowa:", date.today().year - 1, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_zerowej = rok
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZEROWA,
            polecenia.potwierdz_zerowa_sprzedaz_vat,
            opis=f"Zerowa sprzedaż VAT za {rok} r.",
            rok=rok,
        )

    def _cofnij_zerowa_sprzedaz(self) -> None:
        # Cofnięcie tej samej funkcją co `maly-podatnik zerowa-sprzedaz cofnij` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Zerowa sprzedaż VAT", "Rok, którego potwierdzenie cofasz:", date.today().year - 1, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_zerowej = rok
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZEROWA_COFNIJ,
            polecenia.cofnij_zerowa_sprzedaz_vat,
            opis=f"Cofnięcie zerowej sprzedaży VAT za {rok} r.",
            rok=rok,
        )

    def _ustaw_metode_kasowa(self) -> None:
        # Odpowiedź tak/nie wpisuje człowiek, z potwierdzeniem; ta sama funkcja co CLI i strona.
        profil = self._zaznaczony_profil()
        if profil is None:
            return
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Metoda kasowa")
        pytanie.setText(
            f"Profil nr {profil.id} (od {profil.obowiazuje_od.isoformat()}): czy podatnik "
            "rozlicza się metodą kasową (art. 21 ust. 1 ustawy o VAT)?"
        )
        przycisk_tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_tak:
            wartosc = True
        elif pytanie.clickedButton() is przycisk_nie:
            wartosc = False
        else:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_METODA,
            polecenia.ustaw_metode_kasowa_profilu,
            opis=f"Metoda kasowa w profilu nr {profil.id}: {'tak' if wartosc else 'nie'}.",
            profil_id=profil.id,
            metoda_kasowa=wartosc,
        )

    def _pokaz_historie(self) -> None:
        profil = self._zaznaczony_profil()
        if profil is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_HISTORIA,
            polecenia.pobierz_historie_profilu_podatkowego,
            profil.id,
        )
