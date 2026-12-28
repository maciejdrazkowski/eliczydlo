"""Ekran „Kartoteki > Osoby i umowy" — kartoteka płacowa płatnika.

Osoby zgłaszane przez płatnika (pracownik, zleceniobiorca, członek zarządu),
ich umowy i stopa wypadkowa płatnika. Ekran niczego nie liczy: lista, dodanie
umowy, zakończenie i dodanie stopy idą przez `gui.polecenia` do
`uslugi/place.py`. Odmowy usługi (kod niezgodny z rodzajem, nakładanie się
umów, powołanie w jednoosobowej działalności, zły PESEL) wracają jako błąd
domenowy z komunikatem, bez zgadywania.

Tor OBA: płatnikiem bywa jednoosobowa działalność i spółka. Odmowę powołania
dla JDG daje usługa, więc okno nie filtruje rodzajów umów po formie prawnej.

PESEL: w formularzu tylko do wysłania; w tabeli wyłącznie zamaskowany.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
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
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_ubezpieczenie import (
    PodstawaEtatuDialog,
    PoprawOsobeDialog,
    PoprawPodstaweEtatuDialog,
    UsunPodstaweEtatuDialog,
    ZamknijPodstaweEtatuDialog,
)
from eliczydlo.gui.dialogi_zgloszenia_zus import PanelZgloszeniaZus
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.place import (
    PODPOWIEDZ_ZRODLA_STOPY,
    StanStopWypadkowych,
    StopaWypadkowa,
    UmowaPlacowa,
    WplataPfron,
    WynikKorektyUmowy,
    WynikZmiany,
    ZestawienieZfss,
    ZnacznikNiepelnosprawnosci,
    inne_zrodla_umowy,
    opcje_kup,
    opis_wymiaru,
)
from eliczydlo.uslugi.podatki import PodstawaEtatu

_POL_UMOWY = "kartoteka_placowa_umowy"
_POL_STOPY = "kartoteka_placowa_stopy"
_POL_DODAJ_UMOWE = "kartoteka_placowa_dodaj_umowe"
_POL_SKORYGUJ_UMOWE = "kartoteka_placowa_skoryguj_umowe"
_POL_ZAKONCZ_UMOWE = "kartoteka_placowa_zakoncz_umowe"
_POL_DODAJ_STOPE = "kartoteka_placowa_dodaj_stope"
_POL_SKORYGUJ_STOPE = "kartoteka_placowa_skoryguj_stope"
_POL_ZAKONCZ_STOPE = "kartoteka_placowa_zakoncz_stope"
_POL_STATUS_OSOBY = "kartoteka_placowa_status_osoby"
_POL_DANE_OSOBY = "kartoteka_placowa_dane_osoby"
_POL_DANE_OSOBY_STAN = "kartoteka_placowa_dane_osoby_stan"
_POL_ZNACZNIK = "kartoteka_placowa_znacznik"
_POL_ZNACZNIK_ZAMKNIJ = "kartoteka_placowa_znacznik_zamknij"
_POL_ZNACZNIK_USUN = "kartoteka_placowa_znacznik_usun"
_POL_ZFSS_DOBROWOLNY = "kartoteka_placowa_zfss_dobrowolny"
_POL_ZESTAWIENIE_PFRON = "kartoteka_placowa_zestawienie_pfron"
_POL_ZESTAWIENIE_ZFSS = "kartoteka_placowa_zestawienie_zfss"
_POL_ZWOLNIENIE = "kartoteka_placowa_zwolnienie_art21"
_POL_FEP = "kartoteka_placowa_znacznik_fep"
_POL_FEP_ZAKONCZ = "kartoteka_placowa_zakoncz_fep"
_POL_IWA_CIAGLOSC = "kartoteka_placowa_iwa_ciaglosc"
_POL_PODSTAWA_ETATU = "kartoteka_placowa_podstawa_etatu"
_POL_ZAMKNIJ_PODSTAWE_ETATU = "kartoteka_placowa_zamknij_podstawe_etatu"
_POL_PODSTAWY = "kartoteka_placowa_podstawy"
_POL_POPRAW_PODSTAWE_ETATU = "kartoteka_placowa_popraw_podstawe_etatu"
_POL_USUN_PODSTAWE_ETATU = "kartoteka_placowa_usun_podstawe_etatu"
_POL_POPRAW_OSOBE = "kartoteka_placowa_popraw_osobe"
_POL_ZNACZNIKI = "kartoteka_placowa_znaczniki"

_KOLUMNY_UMOW = (
    "Osoba",
    "PESEL",
    "Rodzaj",
    "Wymiar etatu",
    "Od",
    "Do",
    "Kod tytułu",
    "Zakres składek",
    "KUP",
    "PIT-2",
    "PPK",
    "Inne źródła",
)
_KOLUMNY_STOP = ("Od", "Do", "Stopa", "Źródło")
_KOLUMNY_PODSTAW = ("Miesiąc od", "Miesiąc do", "Kwota za miesiąc (zł)")
_KOLUMNY_ZNACZNIKOW = ("Nr", "Osoba", "Stopień", "Od", "Do", "Podstawa")
_ZDANIE_PODSTAWY_BEZ_OSOBY = "Zaznacz osobę w tabeli „Osoby i umowy”, żeby zobaczyć jej podstawę z etatu."
_ZDANIE_ZNACZNIKOW_PUSTE = "W kartotece nie ma znacznika niepełnosprawności."
_ZDANIE_PODSTAWY_PUSTE = (
    "Ta osoba nie ma jeszcze podstawy z etatu. Zbieg tytułów odmawia za każdy miesiąc bez niej."
)

#: Wartość pozycji „— wybierz —". Każde pole formularza musi mieć jawny wybór,
#: a nie domyślną wartość, której program by zgadywał.
_WYBIERZ = "__wybierz__"

_RODZAJE: tuple[tuple[str, str], ...] = (
    ("umowa_o_prace", "Umowa o pracę"),
    ("umowa_zlecenia", "Umowa zlecenia"),
    ("umowa_o_dzielo", "Umowa o dzieło"),
    ("powolanie", "Powołanie (członek zarządu)"),
)
_ODPLATNOSC: tuple[tuple[str, str], ...] = (("tak", "Tak, wypłacana"), ("nie", "Nie, nieodpłatna"))
_KODY: tuple[tuple[str, str], ...] = (
    ("011000", "011000 — umowa o pracę"),
    ("041100", "041100 — umowa zlecenia"),
    ("225000", "225000 — powołanie z wynagrodzeniem"),
    ("", "brak — bez kodu (powołanie nieodpłatne, umowa o dzieło)"),
)
def _kup_wybory(na_dzien: date) -> tuple[tuple[str, str], ...]:
    """Rodzaje KUP z udziałami z rejestru na dzień: 20 % dla zlecenia i dzieła, 50 % z praw autorskich."""
    procent_zlecenia = rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_ZLECENIA, na_dzien)
    procent_tworcy = rejestr_regul.procent_tekst(rejestr_regul.KUP_PROCENT_TWORCA, na_dzien)
    return (
        ("podstawowe", "Podstawowe"),
        ("podwyzszone", "Podwyższone"),
        ("procent20", f"{procent_zlecenia}% (zlecenie, dzieło)"),
        ("tworca", f"{procent_tworcy}% z praw autorskich (twórca)"),
        ("brak", "Brak"),
    )
_PIT2: tuple[tuple[str, str], ...] = (("tak", "Tak"), ("nie", "Nie"))
_PIT2_PLATNIKOW: tuple[tuple[str, str], ...] = (
    ("1", "Jeden płatnik (1/12)"),
    ("2", "Dwóch płatników (1/24)"),
    ("3", "Trzech płatników (1/36)"),
)
_WNIOSEK_31C: tuple[tuple[str, str], ...] = (("nie", "Nie"), ("tak", "Tak"))
_ZARZAD_INNY: tuple[tuple[str, str], ...] = (("tak", "Tak"), ("nie", "Nie"))
_DZIELO_NA_RZECZ: tuple[tuple[str, str], ...] = (("tak", "Tak"), ("nie", "Nie"))
_ZWOLNIENIE_FP: tuple[tuple[str, str], ...] = (
    ("powrot_z_urlopu", "Powrót z urlopu macierzyńskiego, rodzicielskiego lub wychowawczego (36 mies.)"),
    ("bezrobotny_50", "Bezrobotny 50+ z ewidencji PUP (12 mies.)"),
    ("bezrobotny_do_30", "Skierowany bezrobotny do 30 lat z PUP (12 mies.)"),
)
_PPK: tuple[tuple[str, str], ...] = (
    ("nie_uczestniczy", "Nie uczestniczy"),
    ("uczestniczy", "Uczestniczy"),
)
_OSWIADCZENIA: tuple[tuple[str, str], ...] = (
    ("student_do_26", "Student do 26 lat (bez składek ZUS i zdrowotnej)"),
    ("zbieg_z_etatem", "Zbieg z etatem (podstawa z etatu w każdej pozycji)"),
)


def _owin(uklad: QLayout) -> QWidget:
    """Owija poziomy pasek kontrolek w `QWidget`, żeby dało się go dodać
    do `Karta.dodaj` — patrz `screens/rachunki_bankowe._owin`, ten sam powód."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


def _combo(wartosci: tuple[tuple[str, str], ...]) -> QComboBox:
    combo = QComboBox()
    combo.addItem("— wybierz —", userData=_WYBIERZ)
    for wartosc, etykieta in wartosci:
        combo.addItem(etykieta, userData=wartosc)
    return combo


def _wybrane(combo: QComboBox) -> str | None:
    wartosc = combo.currentData()
    return None if wartosc == _WYBIERZ else wartosc


def _etykieta(wartosci: tuple[tuple[str, str], ...], klucz: str) -> str:
    return dict(wartosci).get(klucz, klucz)


class _DodajUmoweDialog(QDialog):
    """„+ Dodaj umowę…" — osoba i jej umowa w jednej czynności, te same pola co
    CLI `place umowa dodaj`. Walidacja tutaj to tylko obecność wyboru; kod
    tytułu, PESEL, nakładanie i odmowy rodzaju sprawdza usługa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj umowę płacową")

        self._imie = QLineEdit()
        self._nazwisko = QLineEdit()
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("11 cyfr — po zapisie na ekranie zamaskowany")
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD — puste, gdy umowa trwa")
        self._rodzaj = _combo(_RODZAJE)
        self._odplatnosc = _combo(_ODPLATNOSC)
        self._kod = _combo(_KODY)
        # KUP układa usługa dla rodzaju i odpłatności (`opcje_kup`), więc lista startuje pusta.
        self._kup = _combo(())
        self._zarzad_inny = _combo(_ZARZAD_INNY)
        self._dzielo_na_rzecz = _combo(_DZIELO_NA_RZECZ)
        self._rodzaj.currentIndexChanged.connect(self._odswiez_kup)
        self._odplatnosc.currentIndexChanged.connect(self._odswiez_kup)
        self._pit2 = _combo(_PIT2)
        self._pit2_platnikow = _combo(_PIT2_PLATNIKOW)
        self._wniosek_31c = _combo(_WNIOSEK_31C)
        self._ppk = _combo(_PPK)
        self._chorobowe = QCheckBox("Dobrowolne chorobowe (tylko umowa zlecenia)")
        self._oswiadczenie = _combo(_OSWIADCZENIA)
        self._oswiadczenie_data = QLineEdit()
        self._oswiadczenie_data.setPlaceholderText("RRRR-MM-DD — tylko z oświadczeniem")
        self._ppk_rezygnacja = QLineEdit()
        self._ppk_rezygnacja.setPlaceholderText("RRRR-MM-DD, tylko przy „nie uczestniczy”")
        self._wymiar = QLineEdit()
        self._wymiar.setPlaceholderText("licznik/mianownik, np. 1/2 — tylko umowa o pracę")
        self._naleznosc = QLineEdit()
        self._naleznosc.setPlaceholderText("kwota w zł, np. 600,00 — zlecenie, dzieło i powołanie")
        self._naleznosc_nieokreslona = QCheckBox("w umowie kwota należności nie jest określona")
        self._zwolnienie_fp = _combo(_ZWOLNIENIE_FP)
        self._zwolnienie_fp_data = QLineEdit()
        self._zwolnienie_fp_data.setPlaceholderText("RRRR-MM-DD: powrót albo zawarcie umowy, tylko z rodzajem")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Imię:", self._imie)
        uklad_formularza.addRow("Nazwisko:", self._nazwisko)
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Rodzaj umowy:", self._rodzaj)
        uklad_formularza.addRow("Odpłatność:", self._odplatnosc)
        uklad_formularza.addRow("Kod tytułu:", self._kod)
        uklad_formularza.addRow("Obowiązuje od:", self._od)
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        uklad_formularza.addRow("KUP:", self._kup)
        uklad_formularza.addRow("Wymiar etatu:", self._wymiar)
        uklad_formularza.addRow("Kwota należności w umowie:", self._naleznosc)
        uklad_formularza.addRow("", self._naleznosc_nieokreslona)
        uklad_formularza.addRow("Zwolnienie z FP i FGŚP:", self._zwolnienie_fp)
        uklad_formularza.addRow("Data zdarzenia zwolnienia:", self._zwolnienie_fp_data)
        uklad_formularza.addRow("Członek zarządu u innego płatnika:", self._zarzad_inny)
        uklad_formularza.addRow("Dzieło na rzecz własnego pracodawcy:", self._dzielo_na_rzecz)
        uklad_formularza.addRow("PIT-2:", self._pit2)
        uklad_formularza.addRow("PIT-2: liczba płatników:", self._pit2_platnikow)
        uklad_formularza.addRow("Wniosek o niepobieranie zaliczek (art. 31c):", self._wniosek_31c)
        uklad_formularza.addRow("PPK:", self._ppk)
        uklad_formularza.addRow("Data rezygnacji z PPK:", self._ppk_rezygnacja)
        uklad_formularza.addRow("", self._chorobowe)
        uklad_formularza.addRow("Oświadczenie o innym tytule:", self._oswiadczenie)
        uklad_formularza.addRow("Data oświadczenia:", self._oswiadczenie_data)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._imie.text().strip():
            brakujace.append("imię")
        if not self._nazwisko.text().strip():
            brakujace.append("nazwisko")
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if not self._od.text().strip():
            brakujace.append("data początku")
        for etykieta, combo in (
            ("rodzaj umowy", self._rodzaj),
            ("odpłatność", self._odplatnosc),
            ("kod tytułu", self._kod),
            ("KUP", self._kup),
            ("PIT-2", self._pit2),
            ("PIT-2: liczba płatników", self._pit2_platnikow),
            ("wniosek o niepobieranie zaliczek (art. 31c)", self._wniosek_31c),
            ("PPK", self._ppk),
        ):
            if _wybrane(combo) is None:
                brakujace.append(etykieta)
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def _odswiez_kup(self) -> None:
        """Lista KUP z usługi dla wybranego rodzaju i odpłatności. Bez obu wyborów zostaje „— wybierz —”."""
        rodzaj = _wybrane(self._rodzaj)
        odplatnosc = _wybrane(self._odplatnosc)
        self._kup.clear()
        self._kup.addItem("— wybierz —", userData=_WYBIERZ)
        if rodzaj is None or odplatnosc is None:
            return
        etykiety = dict(_kup_wybory(date.today()))
        for kup in opcje_kup(rodzaj, wynagradzany=odplatnosc == "tak"):
            self._kup.addItem(etykiety[kup], userData=kup)

    def dane(self) -> dict[str, object]:
        platnikow = _wybrane(self._pit2_platnikow)
        wniosek = _wybrane(self._wniosek_31c)
        # OK odrzuca puste wybory (`_sprobuj_zaakceptowac`), więc tu oba wybory są wpisane.
        assert platnikow is not None and wniosek is not None, "pusty wybór ma być odrzucony przy OK"
        return {
            "imie": self._imie.text().strip(),
            "nazwisko": self._nazwisko.text().strip(),
            "pesel": self._pesel.text(),
            "rodzaj": _wybrane(self._rodzaj),
            "obowiazuje_od_tekst": self._od.text().strip(),
            "obowiazuje_do_tekst": self._do.text().strip() or None,
            "wynagradzany": _wybrane(self._odplatnosc) == "tak",
            # Pusty kod to świadome „brak" (nieodpłatne powołanie); usługa
            # odrzuca kod, który nie pasuje do rodzaju.
            "kod_tytulu": _wybrane(self._kod),
            "kup": _wybrane(self._kup),
            "pit2": _wybrane(self._pit2) == "tak",
            "pit2_platnikow": int(platnikow),
            "wniosek_31c": wniosek == "tak",
            "zarzad_inny_platnik": None
            if _wybrane(self._zarzad_inny) is None
            else _wybrane(self._zarzad_inny) == "tak",
            "dzielo_na_rzecz_pracodawcy": None
            if _wybrane(self._dzielo_na_rzecz) is None
            else _wybrane(self._dzielo_na_rzecz) == "tak",
            "ppk": _wybrane(self._ppk),
            "ppk_rezygnacja_tekst": self._ppk_rezygnacja.text().strip() or None,
            "dobrowolne_chorobowe": self._chorobowe.isChecked(),
            "oswiadczenie": _wybrane(self._oswiadczenie),
            "oswiadczenie_data_tekst": self._oswiadczenie_data.text().strip() or None,
            "wymiar_etatu": self._wymiar.text().strip() or None,
            "naleznosc_umowy_tekst": self._naleznosc.text().strip() or None,
            "naleznosc_nieokreslona": self._naleznosc_nieokreslona.isChecked(),
            "zwolnienie_fp": _wybrane(self._zwolnienie_fp),
            "zwolnienie_fp_data": self._zwolnienie_fp_data.text().strip() or None,
        }


class _SkorygujUmoweDialog(_DodajUmoweDialog):
    """„Skoryguj umowę…”: te same pola co dodanie, wypełnione stanem umowy.
    Osoba (imię, nazwisko, PESEL) nie jest edytowalna: korekta zmienia tylko umowę."""

    def __init__(self, umowa: UmowaPlacowa, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Skoryguj umowę płacową")
        self._imie.setText(umowa.imie)
        self._nazwisko.setText(umowa.nazwisko)
        self._pesel.setText(umowa.pesel_zamaskowany)
        for pole in (self._imie, self._nazwisko, self._pesel):
            pole.setEnabled(False)
        self._pesel.setToolTip("PESEL nie zmienia się w korekcie umowy.")
        self._od.setText(umowa.obowiazuje_od.isoformat())
        self._do.setText(umowa.obowiazuje_do.isoformat() if umowa.obowiazuje_do else "")
        self._ustaw_combo(self._rodzaj, umowa.rodzaj)
        self._ustaw_combo(self._odplatnosc, "tak" if umowa.wynagradzany else "nie")
        self._ustaw_combo(self._kod, umowa.kod_tytulu or "")
        self._ustaw_combo(self._kup, umowa.kup)
        self._ustaw_combo(
            self._zarzad_inny,
            "" if umowa.zarzad_inny_platnik is None else "tak" if umowa.zarzad_inny_platnik else "nie",
        )
        self._ustaw_combo(
            self._dzielo_na_rzecz,
            "" if umowa.dzielo_na_rzecz_pracodawcy is None else "tak" if umowa.dzielo_na_rzecz_pracodawcy else "nie",
        )
        self._ustaw_combo(self._pit2, "tak" if umowa.pit2 else "nie")
        self._ustaw_combo(self._pit2_platnikow, str(umowa.pit2_platnikow))
        self._ustaw_combo(self._wniosek_31c, "tak" if umowa.wniosek_31c else "nie")
        self._ustaw_combo(self._ppk, umowa.ppk)
        self._ppk_rezygnacja.setText(umowa.ppk_rezygnacja.isoformat() if umowa.ppk_rezygnacja else "")
        self._wymiar.setText(umowa.wymiar_etatu or "")
        self._naleznosc.setText("" if umowa.naleznosc_umowy is None else str(umowa.naleznosc_umowy))
        self._naleznosc_nieokreslona.setChecked(umowa.naleznosc_nieokreslona)
        self._ustaw_combo(self._zwolnienie_fp, umowa.zwolnienie_fp or "")
        self._zwolnienie_fp_data.setText(umowa.zwolnienie_fp_data.isoformat() if umowa.zwolnienie_fp_data else "")
        self._chorobowe.setChecked("chorobowe" in umowa.zakres and umowa.rodzaj == "umowa_zlecenia")
        self._ustaw_combo(self._oswiadczenie, umowa.oswiadczenie or "")
        self._oswiadczenie_data.setText(
            umowa.oswiadczenie_data.isoformat() if umowa.oswiadczenie_data else ""
        )

    @staticmethod
    def _ustaw_combo(combo: QComboBox, wartosc: str) -> None:
        """Ustawia pozycję combo po wartości; brak dopasowania to „— wybierz —”, nie zgadywanie."""
        for i in range(combo.count()):
            if combo.itemData(i) == (wartosc or _WYBIERZ):
                combo.setCurrentIndex(i)
                return
        combo.setCurrentIndex(0)


class _ZakonczStopeDialog(QDialog):
    """Jedna data: ostatni dzień stopy. Odmowa, gdy okres jest rozliczony w DRA."""

    def __init__(self, stopa: str, od: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zakończ stopę wypadkową")
        etykieta_info = QLabel(f"Stopa {stopa} % obowiązuje od {od}. Podaj ostatni dzień stopy.")
        etykieta_info.setWordWrap(True)
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD")
        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._do.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj datę końca stopy.")
            return
        self.accept()

    def data(self) -> str:
        return self._do.text().strip()


class _ZakonczUmoweDialog(QDialog):
    """Jedna data: ostatni dzień umowy. Historia i składki z okresu zostają."""

    def __init__(self, osoba: str, od: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zakończ umowę")
        etykieta_info = QLabel(
            f"Umowa {osoba} obowiązuje od {od}. Podaj ostatni dzień umowy; "
            "wpis zostaje w kartotece z historią, a składki z okresu nie zmieniają się."
        )
        etykieta_info.setWordWrap(True)
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._do.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj datę końca umowy.")
            return
        self.accept()

    def data(self) -> str:
        return self._do.text().strip()


class _DodajStopeDialog(QDialog):
    """„+ Dodaj stopę wypadkową…" — stopa bez źródła nie trafia do programu,
    więc źródło jest obowiązkowe (pilnuje też usługa)."""

    def __init__(self, *, zakres: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj stopę wypadkową")
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD — puste, gdy obowiązuje dalej")
        self._stopa = QLineEdit()
        self._stopa.setPlaceholderText(zakres)
        self._podstawa = QLineEdit()
        self._podstawa.setPlaceholderText(PODPOWIEDZ_ZRODLA_STOPY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Obowiązuje od:", self._od)
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        uklad_formularza.addRow("Stopa (%):", self._stopa)
        uklad_formularza.addRow("Źródło stopy:", self._podstawa)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._od.text().strip():
            brakujace.append("data początku")
        if not self._stopa.text().strip():
            brakujace.append("stopa")
        if not self._podstawa.text().strip():
            brakujace.append("źródło stopy")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "obowiazuje_od_tekst": self._od.text().strip(),
            "obowiazuje_do_tekst": self._do.text().strip() or None,
            "stopa_tekst": self._stopa.text().strip(),
            "podstawa": self._podstawa.text().strip(),
        }


_PRAWO_EMERYTURY_RENTY: tuple[tuple[str, str], ...] = (
    ("nie", "Nie, bez emerytury i renty"),
    ("emerytura", "Emerytura"),
    ("renta", "Renta"),
)
_STOPIEN_NIEPELNOSPRAWNOSCI: tuple[tuple[str, str], ...] = (
    ("0", "0 — bez orzeczenia"),
    ("1", "1 — lekki"),
    ("2", "2 — umiarkowany"),
    ("3", "3 — znaczny"),
    ("4", "4 — orzeczenie do 16. roku życia"),
)


class _ZnacznikZmianaDialog(QDialog):
    """Zamknięcie znacznika bez końca ostatnim dniem okna albo usunięcie błędnego wpisu z powodem, który idzie do
    dziennika. Numer znacznika to numer z tabeli „Znaczniki niepełnosprawności” na tym ekranie albo
    z `place znacznik lista`; program nie zgaduje, który wpis jest właściwy."""

    def __init__(self, tytul: str, *, z_data: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._z_data = z_data
        self._numer = QLineEdit()
        self._numer.setPlaceholderText("numer z listy znaczników")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD")
        self._powod = QLineEdit()
        self._powod.setPlaceholderText("dlaczego wpis był błędny")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Numer znacznika:", self._numer)
        if z_data:
            uklad_formularza.addRow("Ostatni dzień okna:", self._do)
        else:
            uklad_formularza.addRow("Powód usunięcia:", self._powod)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._numer.text().strip().isdigit():
            brakujace.append("numer znacznika (liczba)")
        if self._z_data and not self._do.text().strip():
            brakujace.append("ostatni dzień okna")
        if not self._z_data and not self._powod.text().strip():
            brakujace.append("powód usunięcia")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        dane: dict[str, object] = {"znacznik_id": int(self._numer.text().strip())}
        if self._z_data:
            dane["do_tekst"] = self._do.text().strip()
        else:
            dane["powod"] = self._powod.text()
        return dane


class _ZnacznikDialog(QDialog):
    """„Znacznik niepełnosprawności”: stopień z orzeczenia, okno dat i podstawa. Bez podstawy nie zapisuje się."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Znacznik niepełnosprawności")
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("PESEL osoby z umową w kartotece")
        self._stopien = _combo((("lekki", "lekki"), ("umiarkowany", "umiarkowany"), ("znaczny", "znaczny")))
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD, puste = bez terminu")
        self._podstawa = QLineEdit()
        self._podstawa.setPlaceholderText("numer orzeczenia albo decyzji")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Stopień:", self._stopien)
        uklad_formularza.addRow("Od:", self._od)
        uklad_formularza.addRow("Do:", self._do)
        uklad_formularza.addRow("Podstawa:", self._podstawa)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if _wybrane(self._stopien) is None:
            brakujace.append("stopień")
        if not self._od.text().strip():
            brakujace.append("od kiedy")
        if not self._podstawa.text().strip():
            brakujace.append("podstawa")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "pesel_tekst": self._pesel.text().strip(),
            "stopien_tekst": _wybrane(self._stopien),
            "od_tekst": self._od.text().strip(),
            "do_tekst": self._do.text().strip() or None,
            "podstawa": self._podstawa.text(),
        }


class _ZfssDialog(QDialog):
    """ZFŚS na wniosek pracodawcy poniżej progu 50 etatów (art. 3 ust. 1 ustawy o ZFŚS). Wybór „tak” albo „nie”
    musi być jawny: włączenie i wyłączenie funduszu to decyzja pracodawcy, a odznaczone pole nie jest decyzją."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Fundusz socjalny na wniosek")
        self._wybor = _combo(
            (
                ("tak", "tak — fundusz na wniosek włączony"),
                ("nie", "nie — fundusz na wniosek wyłączony"),
            )
        )

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QFormLayout(self)
        uklad.addRow("Fundusz na wniosek pracodawcy (poniżej 50 etatów):", self._wybor)
        uklad.addRow(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if _wybrane(self._wybor) is None:
            QMessageBox.warning(
                self,
                "Brak wyboru",
                "Wybierz „tak” albo „nie”. Program nie zgaduje, czy fundusz na wniosek ma być włączony.",
            )
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {"wlaczony": _wybrane(self._wybor) == "tak"}


class _OkresDialog(QDialog):
    """Jedno pole na okres (RRRR-MM dla PFRON, RRRR dla ZFŚS) przed zestawieniem."""

    def __init__(self, tytul: str, etykieta: str, podpowiedz: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._pole = QLineEdit()
        self._pole.setPlaceholderText(podpowiedz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QFormLayout(self)
        uklad.addRow(etykieta, self._pole)
        uklad.addRow(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._pole.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj okres.")
            return
        self.accept()

    def tekst(self) -> str:
        return self._pole.text().strip()


class _PfronZestawienieDialog(QDialog):
    """Miesiąc i etaty osób wyłączonych ze stanu za miesiąc (art. 21 ust. 5). Puste pole wyłączeń nie jest zerem:
    przy stanie od progu usługa odmawia i pyta, zamiast liczyć wpłatę. Osoby z orzeczeniem wyłączone z tych
    etatów podaje się w osobnym polu, bo wychodzą też z licznika niepełnosprawnych."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wpłata PFRON")
        self._okres = QLineEdit()
        self._okres.setPlaceholderText("RRRR-MM")
        self._wylaczone = QLineEdit()
        self._wylaczone.setPlaceholderText("0, gdy nikogo nie wyłączono")
        self._z_orzeczeniem = QLineEdit()
        self._z_orzeczeniem.setPlaceholderText("0, gdy wyłączonych z orzeczeniem nie było")

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QFormLayout(self)
        uklad.addRow("Miesiąc:", self._okres)
        uklad.addRow("Etaty osób wyłączonych za miesiąc (art. 21 ust. 5):", self._wylaczone)
        uklad.addRow("z tego osób z orzeczeniem na urlopie bezpłatnym:", self._z_orzeczeniem)
        uklad.addRow(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._okres.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc.")
            return
        self.accept()

    def okres(self) -> str:
        return self._okres.text().strip()

    def wylaczone(self) -> str:
        return self._wylaczone.text().strip()

    def z_orzeczeniem(self) -> str:
        return self._z_orzeczeniem.text().strip()


def _potwierdzenie_zapisu(id_polecenia: object, wynik: object, dane: dict[str, object]) -> str:
    """Tekst po zapisie znacznika albo ZFŚS. Numer znacznika jest w nim jawnie: po zamknięciu i usunięciu wpisu to
    numer wskazuje wpis, a usługa nie zwraca nic poza zapisem w dzienniku."""
    if id_polecenia == _POL_ZNACZNIK:
        return f"Zapisano znacznik niepełnosprawności, numer {wynik}."
    if id_polecenia == _POL_ZNACZNIK_ZAMKNIJ:
        return f"Zamknięto znacznik nr {dane['znacznik_id']}. Nowy koniec jest w tabeli na ekranie."
    if id_polecenia == _POL_ZNACZNIK_USUN:
        return f"Usunięto znacznik nr {dane['znacznik_id']}. Ślad z powodem jest w dzienniku."
    assert id_polecenia == _POL_ZFSS_DOBROWOLNY, "potwierdzenie zapisu tylko dla znaczników i ZFŚS"
    return f"Fundusz na wniosek pracodawcy: {'włączony' if dane['wlaczony'] else 'wyłączony'}."


def _opis_pfron(wplata: WplataPfron) -> str:
    """Zestawienie PFRON do przepisania do DEK-I-0. Tekst z wyniku usługi, bez liczenia."""
    if not wplata.obowiazek:
        return f"Brak obowiązku wpłaty: {wplata.powod_braku}"
    return (
        f"Wpłata za {wplata.okres}: {wplata.kwota} zł\n"
        f"Etaty zatrudnienia przed wyłączeniami: {wplata.etaty_zatrudnienia}, wyłączone: {wplata.wylaczone_etaty} "
        f"(z nich z orzeczeniem: {wplata.wylaczone_z_orzeczeniem}), niepełnosprawnych: {wplata.etaty_niepelnosprawnych}, "
        f"brakujące do 6 %: {wplata.brakujace_etaty}\n"
        f"Przeciętne wynagrodzenie: {wplata.przecietne_wynagrodzenie} zł"
        + (f"\nZastrzeżenie: {wplata.zastrzezenie}" if wplata.zastrzezenie else "")
    )


def _opis_zfss(zestawienie: ZestawienieZfss) -> str:
    odpis = zestawienie.odpis
    if odpis.kwota == 0:
        return f"Brak odpisu: {odpis.powod_braku}"
    wynik = f"Odpis za {zestawienie.rok}: {odpis.kwota} zł"
    if odpis.terminy_ustawowe:
        wynik += f"\nDo 31 maja: {odpis.pierwsza_rata} zł, do 30 września: {odpis.druga_rata} zł"
    else:
        wynik += "\nRaty bez terminów ustawowych (fundusz na wniosek pracodawcy, art. 6 ust. 2a)"
    if odpis.zastrzezenie:
        wynik += f"\nZastrzeżenie: {odpis.zastrzezenie}"
    if zestawienie.planowana:
        wynik += (
            "\nKwota planowana: miesiące, które jeszcze nie minęły, liczą się ze stanu etatów na dziś. "
            "Po końcu roku skoryguj do faktycznej przeciętnej."
        )
    return wynik


class _StatusOsobyDialog(QDialog):
    """„Status osoby” — prawo do emerytury lub renty i stopień niepełnosprawności z orzeczenia.
    Te dwa pola idą do kodu tytułu w DRA i RCA; program nie zgaduje ich z żadnego źródła."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Status osoby")
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("PESEL osoby z umową w kartotece")
        self._prawo = _combo(_PRAWO_EMERYTURY_RENTY)
        self._stopien = _combo(_STOPIEN_NIEPELNOSPRAWNOSCI)
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD, pierwszy dzień miesiąca")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Emerytura lub renta:", self._prawo)
        uklad_formularza.addRow("Niepełnosprawność:", self._stopien)
        uklad_formularza.addRow("Obowiązuje od:", self._od)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if _wybrane(self._prawo) is None:
            brakujace.append("emerytura lub renta")
        if _wybrane(self._stopien) is None:
            brakujace.append("niepełnosprawność")
        if not self._od.text().strip():
            brakujace.append("obowiązuje od")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "pesel_tekst": self._pesel.text().strip(),
            "prawo_emerytury_renty": _wybrane(self._prawo),
            "stopien_tekst": _wybrane(self._stopien),
            "od_dnia_tekst": self._od.text().strip(),
        }


class _DaneZgloszeniaOsobyDialog(QDialog):
    """„Dane osoby do zgłoszenia”: blok IV (nazwisko rodowe, obywatelstwo), kod zawodu, kod oddziału NFZ i adresy
    do ZUA i ZZA. Program ich nie zgaduje: wpisuje je człowiek z dokumentów osoby. Dotyczy pracownika z umową
    i właściciela. Adres zamieszkania i do korespondencji zostawia się pusty, gdy jest taki jak zameldowania."""

    def __init__(self, pesel: str, stan: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dane osoby do zgłoszenia")
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("PESEL osoby w kartotece: pracownika albo właściciela")
        self._nazwisko_rodowe = QLineEdit()
        self._obywatelstwo = QLineEdit()
        self._obywatelstwo.setPlaceholderText("np. POLSKIE, do 22 znaków")
        self._kod_zawodu = QLineEdit()
        self._kod_zawodu.setPlaceholderText("6 cyfr")
        self._kod_oddzialu_nfz = QLineEdit()
        self._kod_oddzialu_nfz.setPlaceholderText("np. 07R; kody 01R–16R")
        self._pola_adresu: dict[str, QLineEdit] = {}

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Nazwisko rodowe:", self._nazwisko_rodowe)
        uklad_formularza.addRow("Obywatelstwo:", self._obywatelstwo)
        uklad_formularza.addRow("Kod wykonywanego zawodu:", self._kod_zawodu)
        uklad_formularza.addRow("Kod oddziału NFZ:", self._kod_oddzialu_nfz)
        self._dodaj_adres(uklad_formularza, "zameldowanie", "Adres zameldowania (wymagany)", z_gmina=True)
        self._dodaj_adres(
            uklad_formularza, "zamieszkanie", "Adres zamieszkania (tylko gdy inny niż zameldowania)", z_gmina=True
        )
        self._dodaj_adres(
            uklad_formularza, "korespondencja", "Adres do korespondencji (tylko gdy inny)", z_gmina=False
        )

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        # Formularz startuje z zapisanymi danymi z kartoteki: pusty zapis kasuje pole tylko wtedy, gdy użytkownik je wyczyści.
        # PESEL przychodzi z kartoteki razem z zapisanymi danymi: zmiana na inny PESEL dałaby zapis pod cudzą osobę.
        self._pesel.setText(pesel)
        self._pesel.setReadOnly(True)
        for pole, klucz in (
            (self._nazwisko_rodowe, "nazwisko_rodowe"),
            (self._obywatelstwo, "obywatelstwo"),
            (self._kod_zawodu, "kod_zawodu"),
            (self._kod_oddzialu_nfz, "kod_oddzialu_nfz"),
        ):
            pole.setText(stan.get(klucz, ""))
        for klucz, pole_adresu in self._pola_adresu.items():
            pole_adresu.setText(stan.get(klucz, ""))

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _dodaj_adres(self, uklad: QFormLayout, prefiks: str, naglowek: str, *, z_gmina: bool) -> None:
        """Pola adresu pod nazwą `<prefiks>_<pole>`, tak jak przyjmuje je usługa `zapisz_dane_zgloszenia_osoby`."""
        uklad.addRow(QLabel(naglowek))
        pola: list[tuple[str, str]] = [("kod", "Kod pocztowy:"), ("miejscowosc", "Miejscowość:")]
        if z_gmina:
            pola.append(("gmina", "Gmina / dzielnica:"))
        pola += [("ulica", "Ulica:"), ("dom", "Numer domu:"), ("lokal", "Numer lokalu:"), ("telefon", "Telefon:")]
        for klucz, etykieta in pola:
            pole = QLineEdit()
            self._pola_adresu[f"{prefiks}_{klucz}"] = pole
            uklad.addRow(etykieta, pole)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if not self._nazwisko_rodowe.text().strip():
            brakujace.append("nazwisko rodowe")
        if not self._obywatelstwo.text().strip():
            brakujace.append("obywatelstwo")
        if not self._kod_zawodu.text().strip():
            brakujace.append("kod wykonywanego zawodu")
        if not self._kod_oddzialu_nfz.text().strip():
            brakujace.append("kod oddziału NFZ")
        for klucz, nazwa in (
            ("zameldowanie_kod", "kod pocztowy zameldowania"),
            ("zameldowanie_miejscowosc", "miejscowość zameldowania"),
            ("zameldowanie_dom", "numer domu zameldowania"),
        ):
            if not self._pola_adresu[klucz].text().strip():
                brakujace.append(nazwa)
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        wynik: dict[str, object] = {
            "pesel_tekst": self._pesel.text().strip(),
            "nazwisko_rodowe": self._nazwisko_rodowe.text().strip(),
            "obywatelstwo": self._obywatelstwo.text().strip(),
            "kod_zawodu": self._kod_zawodu.text().strip(),
            "kod_oddzialu_nfz": self._kod_oddzialu_nfz.text().strip(),
        }
        wynik.update({klucz: pole.text().strip() for klucz, pole in self._pola_adresu.items()})
        return wynik


#: Pierwsza pozycja to brak wyboru (klucz ""), a kasowanie zwolnienia (klucz None) trzeba wybrać jawnie.
_RODZAJE_ZWOLNIENIA_ART21: tuple[tuple[str, str | None], ...] = (
    ("— wybierz —", ""),
    ("— brak (kasuje zwolnienie) —", None),
    ("pkt 152: powrót z zagranicy", "powrot_152"),
    ("pkt 153: rodzina 4+", "rodzina_153"),
    ("pkt 154: praca po wieku emerytalnym", "emeryt_154"),
)


class _ZnacznikFepDialog(QDialog):
    """Znacznik FEP w kartotece osoby: od którego dnia składka się liczy i podstawa (tekst z uzasadnieniem).
    Program nie ocenia pracy; pusta data albo podstawa to odmowa usługi, nie wartość domyślna."""

    def __init__(self, u: UmowaPlacowa, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Znacznik FEP: {u.imie} {u.nazwisko}")
        self._od_dnia = QLineEdit()
        self._od_dnia.setObjectName("fep_od_dnia")
        self._od_dnia.setPlaceholderText("RRRR-MM-DD")
        self._podstawa = QLineEdit()
        self._podstawa.setObjectName("fep_podstawa")
        self._podstawa.setPlaceholderText("na jakiej podstawie praca jest szczególna")
        formularz = QFormLayout(self)
        formularz.addRow("Od dnia (składka w miesiącach objętych znacznikiem w całości)", self._od_dnia)
        formularz.addRow("Podstawa", self._podstawa)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        formularz.addRow(przyciski)

    def dane(self) -> dict[str, str]:
        return {"od_dnia_tekst": self._od_dnia.text().strip(), "podstawa": self._podstawa.text()}


class _ZakonczenieFepDialog(QDialog):
    """Ostatni dzień obowiązku FEP (art. 35 ust. 2 ustawy o emeryturach pomostowych). Pusta data to odmowa usługi."""

    def __init__(self, u: UmowaPlacowa, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zakończenie FEP: {u.imie} {u.nazwisko}")
        self._do_dnia = QLineEdit()
        self._do_dnia.setObjectName("fep_do_dnia")
        self._do_dnia.setPlaceholderText("RRRR-MM-DD")
        formularz = QFormLayout(self)
        formularz.addRow("Ostatni dzień pracy w szczególnych warunkach", self._do_dnia)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        formularz.addRow(przyciski)

    def dane(self) -> dict[str, str]:
        return {"do_dnia_tekst": self._do_dnia.text().strip()}


class _ZwolnienieArt21Dialog(QDialog):
    """„Zwolnienie z art. 21 ust. 1 pkt 152–154”: rodzaj i data oświadczenia pracownika. Program nie
    zgaduje warunków: rok z pkt 152 i liczbę dzieci z pkt 153 podaje oświadczenie, a odmowę wraca usługa."""

    def __init__(self, umowa: UmowaPlacowa, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zwolnienie z art. 21 ust. 1 pkt 152–154")
        self._rodzaj = QComboBox()
        for etykieta, klucz in _RODZAJE_ZWOLNIENIA_ART21:
            self._rodzaj.addItem(etykieta, klucz)
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD, data oświadczenia pracownika")
        self._rok_od = QLineEdit()
        self._rok_od.setPlaceholderText("tylko pkt 152: pierwszy z czterech lat, np. 2027")
        self._dzieci = QLineEdit()
        self._dzieci.setPlaceholderText("tylko pkt 153: liczba dzieci, co najmniej 4")
        # Okno pokazuje zapisany stan umowy, żeby „Ok” z samą datą nie kasowało zwolnienia.
        if umowa.zwolnienie_art21 is not None:
            self._rodzaj.setCurrentIndex(self._rodzaj.findData(umowa.zwolnienie_art21))
        if umowa.zwolnienie_data is not None:
            self._data.setText(umowa.zwolnienie_data.isoformat())
        if umowa.zwolnienie_rok_od is not None:
            self._rok_od.setText(str(umowa.zwolnienie_rok_od))
        if umowa.zwolnienie_dzieci is not None:
            self._dzieci.setText(str(umowa.zwolnienie_dzieci))

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Osoba:", QLabel(f"{umowa.imie} {umowa.nazwisko}"))
        uklad_formularza.addRow("Zwolnienie:", self._rodzaj)
        uklad_formularza.addRow("Data oświadczenia:", self._data)
        uklad_formularza.addRow("Rok pierwszy z czterech lat:", self._rok_od)
        uklad_formularza.addRow("Liczba dzieci:", self._dzieci)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def accept(self) -> None:
        if self._rodzaj.currentData() == "":
            QMessageBox.warning(
                self,
                "Brak wyboru",
                "Wybierz rodzaj zwolnienia albo „— brak (kasuje zwolnienie) —”, jeśli zwolnienie ma zniknąć.",
            )
            return
        super().accept()

    def dane(self) -> dict[str, object]:
        rodzaj = self._rodzaj.currentData()
        if rodzaj is None:
            # Kasowanie nie przyjmuje danych: pola z zapisanego stanu nie mogą zostać w zapytaniu.
            return {"rodzaj": None, "data_tekst": "", "rok_od_tekst": "", "dzieci_tekst": ""}
        return {
            "rodzaj": rodzaj,
            "data_tekst": self._data.text().strip(),
            "rok_od_tekst": self._rok_od.text().strip(),
            "dzieci_tekst": self._dzieci.text().strip(),
        }


class EkranKartotekaPlacowa(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self.odswiez
        )
        self._umowy: tuple[UmowaPlacowa, ...] = ()
        self._stopy: tuple[StopaWypadkowa, ...] = ()
        self._zakres_stopy = ""
        #: Odczyty, na które ekran jeszcze czeka. Zasłona znika dopiero, gdy
        #: przyjdą OBA (umowy i stopy), a nie pierwszy z nich.
        self._oczekiwane: set[str] = set()

        self._naglowek = naglowek_ekranu("Kartoteki — Osoby i umowy")

        # zasłona zajętości — rodzic `self`, wzorzec `rachunki_bankowe.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._kafelek_umow = KafelekLiczby("Umów w kartotece", "kartoteki", styl.AKCENT)
        self._kafelek_otwarte = KafelekLiczby("Umów otwartych", "sukces", styl.SUKCES)
        self._kafelek_stopy = KafelekLiczby(
            "Stóp wypadkowych", "oczekuje", styl.TEKST_DRUGORZEDNY
        )

        self._tabela_umow = QTableWidget(0, len(_KOLUMNY_UMOW))
        self._tabela_umow.setHorizontalHeaderLabels(_KOLUMNY_UMOW)
        zastosuj_wyglad_tabeli(self._tabela_umow)
        self._tabela_umow.setMinimumHeight(200)
        self._tabela_umow.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_umow.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tabela_umow.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._tabela_stop = QTableWidget(0, len(_KOLUMNY_STOP))
        self._tabela_stop.setHorizontalHeaderLabels(_KOLUMNY_STOP)
        zastosuj_wyglad_tabeli(self._tabela_stop)
        self._tabela_stop.setMinimumHeight(200)
        self._tabela_stop.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )

        self._werdykt_umow = QLabel()
        self._werdykt_umow.setWordWrap(True)
        self._werdykt_stop = QLabel()
        self._werdykt_stop.setWordWrap(True)

        # Podstawa z etatu należy do osoby, nie do umowy: tabela pokazuje okna osoby ostatnio zaznaczonej
        # w umowach i po zapisie czyta je ponownie, bez względu na to, czy zaznaczenie zostało.
        self._tabela_podstaw = QTableWidget(0, len(_KOLUMNY_PODSTAW))
        self._tabela_podstaw.setHorizontalHeaderLabels(_KOLUMNY_PODSTAW)
        zastosuj_wyglad_tabeli(self._tabela_podstaw)
        self._tabela_podstaw.setMinimumHeight(200)
        self._tabela_podstaw.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tabela_podstaw.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_podstaw.itemSelectionChanged.connect(self._ustaw_stan_podstaw)
        self._werdykt_podstaw = QLabel(_ZDANIE_PODSTAWY_BEZ_OSOBY)
        self._werdykt_podstaw.setWordWrap(True)
        self._osoba_podstaw: int | None = None
        self._podstawy: tuple[PodstawaEtatu, ...] = ()
        self._zajety = False

        # Znaczniki z numerem: numer jest tym, którym zamyka się albo usuwa wpis, więc tabela pokazuje go w pierwszej
        # kolumnie i po każdym zapisie czyta listę od nowa.
        self._tabela_znacznikow = QTableWidget(0, len(_KOLUMNY_ZNACZNIKOW))
        self._tabela_znacznikow.setHorizontalHeaderLabels(_KOLUMNY_ZNACZNIKOW)
        zastosuj_wyglad_tabeli(self._tabela_znacznikow)
        self._tabela_znacznikow.setMinimumHeight(200)
        self._werdykt_znacznikow = QLabel()
        self._werdykt_znacznikow.setWordWrap(True)
        # Potwierdzenie zapisu zależy od tego, co użytkownik wpisał w formularzu, a wynik usługi bywa pusty.
        self._dane_zapisu: dict[str, object] = {}

        # Zgłoszenia ZUS na tym samym ekranie co osoby: ZUA, ZZA, ZWUA dla każdej formy.
        self.panel_zgloszenia_zus = PanelZgloszeniaZus(cfg, watek)

        self._przycisk_dodaj_umowe = QPushButton("+ Dodaj umowę…")
        self._przycisk_dodaj_umowe.setProperty("rola", "glowny")
        self._przycisk_dodaj_umowe.clicked.connect(self._dodaj_umowe)
        self._przycisk_skoryguj_umowe = QPushButton("Skoryguj umowę…")
        self._przycisk_skoryguj_umowe.setEnabled(False)
        self._przycisk_skoryguj_umowe.clicked.connect(self._skoryguj_umowe)
        self._przycisk_zakoncz = QPushButton("Zakończ umowę…")
        self._przycisk_zakoncz.setEnabled(False)
        self._przycisk_zakoncz.clicked.connect(self._zakoncz_umowe)
        self._przycisk_fep = QPushButton("Znacznik FEP…")
        self._przycisk_fep.setEnabled(False)
        self._przycisk_fep.clicked.connect(self._znacznik_fep)
        self._przycisk_fep_zakoncz = QPushButton("Zakończ FEP…")
        self._przycisk_fep_zakoncz.setEnabled(False)
        self._przycisk_fep_zakoncz.clicked.connect(self._zakoncz_fep)
        self._przycisk_zwolnienie = QPushButton("Zwolnienie art. 21…")
        self._przycisk_zwolnienie.setEnabled(False)
        self._przycisk_zwolnienie.clicked.connect(self._zwolnienie)
        self._przycisk_podstawa_etatu = QPushButton("Podstawa z etatu…")
        self._przycisk_podstawa_etatu.setEnabled(False)
        self._przycisk_podstawa_etatu.clicked.connect(self._podstawa_etatu)
        self._przycisk_zamknij_podstawe = QPushButton("Zamknij podstawę z etatu…")
        self._przycisk_zamknij_podstawe.setEnabled(False)
        self._przycisk_zamknij_podstawe.clicked.connect(self._zamknij_podstawe_etatu)
        self._przycisk_popraw_podstawe = QPushButton("Popraw podstawę z etatu…")
        self._przycisk_popraw_podstawe.setEnabled(False)
        self._przycisk_popraw_podstawe.clicked.connect(self._popraw_podstawe)
        self._przycisk_usun_podstawe = QPushButton("Usuń podstawę z etatu…")
        self._przycisk_usun_podstawe.setEnabled(False)
        self._przycisk_usun_podstawe.clicked.connect(self._usun_podstawe)
        self._przycisk_popraw_osobe = QPushButton("Popraw imię i nazwisko…")
        self._przycisk_popraw_osobe.setEnabled(False)
        self._przycisk_popraw_osobe.clicked.connect(self._popraw_osobe)
        self._przycisk_status_osoby = QPushButton("Status osoby…")
        self._przycisk_status_osoby.clicked.connect(self._status_osoby)
        self._przycisk_dane_osoby = QPushButton("Dane do zgłoszenia ZUS…")
        self._przycisk_dane_osoby.clicked.connect(self._dane_osoby)
        self._przycisk_znacznik = QPushButton("Znacznik niepełnosprawności…")
        self._przycisk_znacznik.clicked.connect(self._znacznik)
        self._przycisk_znacznik_zamknij = QPushButton("Zamknij znacznik…")
        self._przycisk_znacznik_zamknij.clicked.connect(self._zamknij_znacznik)
        self._przycisk_znacznik_usun = QPushButton("Usuń znacznik…")
        self._przycisk_znacznik_usun.clicked.connect(self._usun_znacznik)
        self._przycisk_zfss = QPushButton("ZFŚS na wniosek…")
        self._przycisk_zfss.clicked.connect(self._zfss_dobrowolny)
        self._przycisk_zestawienie_pfron = QPushButton("Wpłata PFRON za miesiąc…")
        self._przycisk_zestawienie_pfron.clicked.connect(self._zestawienie_pfron)
        self._przycisk_zestawienie_zfss = QPushButton("Odpis ZFŚS za rok…")
        self._przycisk_zestawienie_zfss.clicked.connect(self._zestawienie_zfss)
        self._przycisk_iwa = QPushButton("Potwierdź ciągłość ZUS-IWA…")
        self._przycisk_iwa.clicked.connect(self._potwierdz_iwa)
        self._przycisk_dodaj_stope = QPushButton("+ Dodaj stopę wypadkową…")
        self._przycisk_dodaj_stope.clicked.connect(self._dodaj_stope)
        self._przycisk_skoryguj_stope = QPushButton("Skoryguj stopę…")
        self._przycisk_skoryguj_stope.setEnabled(False)
        self._przycisk_skoryguj_stope.clicked.connect(self._skoryguj_stope)
        self._przycisk_zakoncz_stope = QPushButton("Zakończ stopę…")
        self._przycisk_zakoncz_stope.setEnabled(False)
        self._przycisk_zakoncz_stope.clicked.connect(self._zakoncz_stope)
        self._tabela_stop.selectionModel().selectionChanged.connect(self._stopa_zmieniona)

        pasek_umow = RzadZawijany()
        pasek_umow.addWidget(self._przycisk_dodaj_umowe)
        pasek_umow.addWidget(self._przycisk_skoryguj_umowe)
        pasek_umow.addWidget(self._przycisk_zakoncz)
        pasek_umow.addWidget(self._przycisk_fep)
        pasek_umow.addWidget(self._przycisk_fep_zakoncz)
        pasek_umow.addWidget(self._przycisk_zwolnienie)
        pasek_umow.addWidget(self._przycisk_podstawa_etatu)
        pasek_umow.addWidget(self._przycisk_zamknij_podstawe)
        pasek_umow.addWidget(self._przycisk_popraw_podstawe)
        pasek_umow.addWidget(self._przycisk_usun_podstawe)
        pasek_umow.addWidget(self._przycisk_popraw_osobe)
        pasek_umow.addWidget(self._przycisk_status_osoby)
        pasek_umow.addWidget(self._przycisk_dane_osoby)
        pasek_umow.addWidget(self._przycisk_znacznik)
        pasek_umow.addWidget(self._przycisk_znacznik_zamknij)
        pasek_umow.addWidget(self._przycisk_znacznik_usun)
        pasek_umow.addWidget(self._przycisk_zfss)
        pasek_umow.addWidget(self._przycisk_zestawienie_pfron)
        pasek_umow.addWidget(self._przycisk_zestawienie_zfss)
        pasek_umow.addWidget(self._przycisk_iwa)

        pasek_stop = QHBoxLayout()
        pasek_stop.addWidget(self._przycisk_dodaj_stope)
        pasek_stop.addWidget(self._przycisk_skoryguj_stope)
        pasek_stop.addWidget(self._przycisk_zakoncz_stope)
        pasek_stop.addStretch()

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (self._kafelek_umow, self._kafelek_otwarte, self._kafelek_stopy):
            kafelki.addWidget(kafelek)

        karta_umow = Karta("Osoby i umowy płacowe")
        karta_umow.dodaj(_owin(pasek_umow))
        karta_umow.dodaj(self._tabela_umow)
        karta_umow.dodaj(self._werdykt_umow)

        karta_stop = Karta("Stopa wypadkowa płatnika")
        karta_stop.dodaj(_owin(pasek_stop))
        karta_stop.dodaj(self._tabela_stop)
        karta_stop.dodaj(self._werdykt_stop)

        karta_podstawy = Karta("Podstawa z etatu wybranej osoby")
        karta_podstawy.dodaj(self._tabela_podstaw)
        karta_podstawy.dodaj(self._werdykt_podstaw)

        karta_znacznikow = Karta("Znaczniki niepełnosprawności")
        karta_znacznikow.dodaj(self._tabela_znacznikow)
        karta_znacznikow.dodaj(self._werdykt_znacznikow)

        # Ekran bywa wyższy niż okno, więc treść przewija się w pionie.
        uklad_tresci = uklad_przewijany(self)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_umow)
        uklad_tresci.addWidget(karta_podstawy)
        uklad_tresci.addWidget(karta_stop)
        uklad_tresci.addWidget(karta_znacznikow)
        uklad_tresci.addWidget(self.panel_zgloszenia_zus)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_UMOWY,
            _POL_STOPY,
            _POL_DODAJ_UMOWE,
            _POL_SKORYGUJ_UMOWE,
            _POL_ZAKONCZ_UMOWE,
            _POL_DODAJ_STOPE,
            _POL_SKORYGUJ_STOPE,
            _POL_ZAKONCZ_STOPE,
            _POL_STATUS_OSOBY,
            _POL_DANE_OSOBY,
            _POL_DANE_OSOBY_STAN,
            _POL_ZWOLNIENIE,
            _POL_IWA_CIAGLOSC,
            _POL_ZNACZNIK,
            _POL_ZNACZNIK_ZAMKNIJ,
            _POL_ZNACZNIK_USUN,
            _POL_ZFSS_DOBROWOLNY,
            _POL_ZESTAWIENIE_PFRON,
            _POL_ZESTAWIENIE_ZFSS,
            _POL_PODSTAWA_ETATU,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            _POL_POPRAW_PODSTAWE_ETATU,
            _POL_USUN_PODSTAWE_ETATU,
            _POL_POPRAW_OSOBE,
            _POL_PODSTAWY,
            _POL_ZNACZNIKI,
            _POL_FEP,
            _POL_FEP_ZAKONCZ,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po `connect`/rejestracji routera — jak w pozostałych ekranach.
        self._pokaz()

    # --- pobieranie danych ---

    def odswiez(self) -> None:
        """Czyta umowy i stopy od nowa. Okno woła to przy wejściu na ekran: umowy mogły się zmienić poza nim
        (inny klient, kopia z serwera), a panel zgłoszeń czyta osoby z tej samej listy co tabela."""
        self._pokaz()

    def _pokaz(self) -> None:
        self._oczekiwane = {_POL_UMOWY, _POL_STOPY, _POL_ZNACZNIKI}
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_UMOWY, polecenia.lista_umow_placowych)
        self._kontekst.wyslij(self._watek, _POL_STOPY, polecenia.stan_stop_wypadkowych)
        self._kontekst.wyslij(self._watek, _POL_ZNACZNIKI, polecenia.lista_znacznikow_niepelnosprawnosci)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie w locie z opuszczonego podmiotu nie wróci tutaj (`przyjmij`
        # je odrzuci), więc zasłona zdejmowana jest jawnie, zanim ruszy ponowne
        # wczytanie. Wzorzec: `rachunki_bankowe.py::_podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._oczekiwane.clear()
        self._umowy = ()
        self._stopy = ()
        self._tabela_umow.setRowCount(0)
        self._tabela_stop.setRowCount(0)
        self._tabela_znacznikow.setRowCount(0)
        self._werdykt_znacznikow.setText("")
        self._werdykt_umow.setText("")
        self._werdykt_stop.setText("")
        self._tabela_podstaw.setRowCount(0)
        self._werdykt_podstaw.setText(_ZDANIE_PODSTAWY_BEZ_OSOBY)
        self._osoba_podstaw = None
        for kafelek in (self._kafelek_umow, self._kafelek_otwarte, self._kafelek_stopy):
            kafelek.ustaw_nieznana()
        self._pokaz()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE_OSOBY_STAN:
            assert isinstance(wynik, dict), "odczyt danych osoby zwraca słownik tekstów"
            self._pokaz_dane_osoby(wynik)
            return
        if id_polecenia == _POL_ZESTAWIENIE_PFRON:
            assert isinstance(wynik, WplataPfron), "zestawienie PFRON zwraca WplataPfron"
            QMessageBox.information(self, "Wpłata na PFRON", _opis_pfron(wynik))
            self._ustaw_zajety(False)
            return
        if id_polecenia == _POL_ZESTAWIENIE_ZFSS:
            assert isinstance(wynik, ZestawienieZfss), "zestawienie ZFSS zwraca ZestawienieZfss"
            QMessageBox.information(self, "Odpis na ZFŚS", _opis_zfss(wynik))
            self._ustaw_zajety(False)
            return
        if id_polecenia == _POL_PODSTAWY:
            self._pokaz_podstawy(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia == _POL_UMOWY:
            self._pokaz_umowy(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_UMOWY)
        elif id_polecenia == _POL_STOPY:
            self._pokaz_stopy(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_STOPY)
        elif id_polecenia == _POL_ZNACZNIKI:
            assert isinstance(wynik, list), "lista znaczników zwraca listę"
            self._pokaz_znaczniki(wynik)
            self._oczekiwane.discard(_POL_ZNACZNIKI)
        elif id_polecenia in (
            _POL_DODAJ_UMOWE,
            _POL_SKORYGUJ_UMOWE,
            _POL_ZAKONCZ_UMOWE,
            _POL_DODAJ_STOPE,
            _POL_SKORYGUJ_STOPE,
            _POL_ZAKONCZ_STOPE,
            _POL_STATUS_OSOBY,
            _POL_DANE_OSOBY,
            _POL_ZWOLNIENIE,
            _POL_IWA_CIAGLOSC,
            _POL_PODSTAWA_ETATU,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            _POL_POPRAW_PODSTAWE_ETATU,
            _POL_USUN_PODSTAWE_ETATU,
            _POL_POPRAW_OSOBE,
            _POL_FEP,
            _POL_FEP_ZAKONCZ,
            _POL_ZNACZNIK,
            _POL_ZNACZNIK_ZAMKNIJ,
            _POL_ZNACZNIK_USUN,
            _POL_ZFSS_DOBROWOLNY,
        ):
            # Zapis przeładowuje oba odczyty; zasłona zdejmie się po nich.
            self._pokaz()
            if id_polecenia == _POL_ZWOLNIENIE and isinstance(wynik, WynikZmiany) and wynik.uwagi:
                QMessageBox.warning(self, "Zwolnienie z art. 21", "\n".join(wynik.uwagi))
            if id_polecenia == _POL_SKORYGUJ_UMOWE and isinstance(wynik, WynikKorektyUmowy) and wynik.uwagi:
                # Zmiana zwolnienia z FP i FGŚP wymienia miesiące z DRA albo zatwierdzoną listą, które zostają bez zmian.
                QMessageBox.information(self, "Zapisano", "\n".join(wynik.uwagi))
            if id_polecenia == _POL_FEP_ZAKONCZ and isinstance(wynik, WynikZmiany) and wynik.uwagi:
                # Zakończenie FEP wymienia zatwierdzone listy, których składka zostaje po tym dniu: korekta DRA.
                QMessageBox.information(self, "Zapisano", "\n".join(wynik.uwagi))
            if id_polecenia in (_POL_ZNACZNIK, _POL_ZNACZNIK_ZAMKNIJ, _POL_ZNACZNIK_USUN, _POL_ZFSS_DOBROWOLNY):
                QMessageBox.information(
                    self, "Zapisano", _potwierdzenie_zapisu(id_polecenia, wynik, self._dane_zapisu)
                )
            if id_polecenia in (_POL_PODSTAWA_ETATU, _POL_ZAMKNIJ_PODSTAWE_ETATU, _POL_POPRAW_PODSTAWE_ETATU, _POL_USUN_PODSTAWE_ETATU) and self._osoba_podstaw is not None:
                self._wczytaj_podstawy(self._osoba_podstaw)
            if id_polecenia in (_POL_PODSTAWA_ETATU, _POL_ZAMKNIJ_PODSTAWE_ETATU, _POL_POPRAW_PODSTAWE_ETATU, _POL_USUN_PODSTAWE_ETATU, _POL_POPRAW_OSOBE):
                # Wynik to komunikat z usługi: przy zmianie z korektą DRA wymienia miesiące do korekty.
                QMessageBox.information(self, "Zapisano", str(wynik))
            return
        if not self._oczekiwane:
            self._ustaw_zajety(False)

    def _pokaz_umowy(self, umowy: tuple[UmowaPlacowa, ...]) -> None:
        zaznaczona = self._zaznaczona_umowa()
        zaznaczone_id = zaznaczona.id if zaznaczona is not None else None
        self._umowy = umowy
        self._tabela_umow.setRowCount(len(umowy))
        for i, u in enumerate(umowy):
            kolumny = (
                f"{u.imie} {u.nazwisko}",
                u.pesel_zamaskowany,
                _etykieta(_RODZAJE, u.rodzaj),
                opis_wymiaru(u),
                u.obowiazuje_od.isoformat(),
                u.obowiazuje_do.isoformat() if u.obowiazuje_do else "trwa",
                u.kod_tytulu or "—",
                ", ".join(u.zakres) or "—",
                _etykieta(_kup_wybory(date.today()), u.kup),
                "tak" if u.pit2 else "nie",
                _etykieta(_PPK, u.ppk),
                inne_zrodla_umowy(u),
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_umow.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._kafelek_umow.ustaw(str(len(umowy)))
        self._kafelek_otwarte.ustaw(str(sum(1 for u in umowy if u.obowiazuje_do is None)))
        # Panel zgłoszeń czyta osoby z tej samej listy: po dodaniu albo korekcie umowy na tym ekranie też się odświeża.
        self.panel_zgloszenia_zus.ustaw_osoby(umowy)
        self._werdykt_umow.setText(
            ""
            if umowy
            else (
                "Brak umów płacowych w kartotece. Dodaj osobę przyciskiem „+ Dodaj umowę…”; "
                "PESEL trafia do bazy, a na ekranie zostaje zamaskowany."
            )
        )
        self._przywroc_zaznaczenie_umowy(zaznaczone_id)

    def _przywroc_zaznaczenie_umowy(self, umowa_id: int | None) -> None:
        """Zaznaczenie wraca do umowy o tym samym id, a nie do tego samego numeru wiersza. Po dodaniu osoby wcześniej
        na liście numer wiersza wskazywałby inną osobę, a zakończenie, korekta czy zwolnienie poszłyby na jej umowę.
        Gdy umowy już nie ma, zaznaczenie znika."""
        for i, u in enumerate(self._umowy):
            if u.id == umowa_id:
                self._tabela_umow.selectRow(i)
                return
        self._tabela_umow.clearSelection()
        self._selekcja_zmieniona()

    def _pokaz_stopy(self, stan: StanStopWypadkowych) -> None:
        stopy = tuple(stan.stopy)
        self._stopy = stopy
        self._zakres_stopy = stan.zakres
        self._tabela_stop.setRowCount(len(stopy))
        for i, s in enumerate(stopy):
            kolumny = (
                s.obowiazuje_od.isoformat(),
                s.obowiazuje_do.isoformat() if s.obowiazuje_do else "trwa",
                f"{s.stopa.replace('.', ',')} %",
                s.podstawa,
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_stop.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._kafelek_stopy.ustaw(str(len(stopy)))
        self._werdykt_stop.setText(stan.komunikat or "")

    def _wczytaj_podstawy(self, ubezpieczony_id: int) -> None:
        self._osoba_podstaw = ubezpieczony_id
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSTAWY,
            polecenia.lista_podstaw_etatu,
            opis="Podstawy z etatu wybranej osoby.",
            ubezpieczony_id=ubezpieczony_id,
        )

    def _pokaz_podstawy(self, podstawy: tuple[PodstawaEtatu, ...]) -> None:
        self._podstawy = podstawy
        self._tabela_podstaw.setRowCount(len(podstawy))
        for i, p in enumerate(podstawy):
            kolumny = (p.miesiac_od, p.miesiac_do or "nadal", p.kwota_tekst)
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_podstaw.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._werdykt_podstaw.setText("" if podstawy else _ZDANIE_PODSTAWY_PUSTE)

    def _pokaz_znaczniki(self, znaczniki: list[ZnacznikNiepelnosprawnosci]) -> None:
        # PESEL w tabeli nie występuje, tak jak na stronie kartoteki.
        self._tabela_znacznikow.setRowCount(len(znaczniki))
        for i, z in enumerate(znaczniki):
            kolumny = (
                str(z.id),
                f"{z.imie} {z.nazwisko}",
                z.stopien,
                z.od.isoformat(),
                z.do.isoformat() if z.do else "bez końca",
                z.podstawa,
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_znacznikow.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._werdykt_znacznikow.setText("" if znaczniki else _ZDANIE_ZNACZNIKOW_PUSTE)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._oczekiwane.clear()
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczona_umowa(self) -> UmowaPlacowa | None:
        indeksy = self._tabela_umow.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._umowy[wiersz] if wiersz < len(self._umowy) else None

    def _zaznaczona_stopa(self) -> StopaWypadkowa | None:
        indeksy = self._tabela_stop.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._stopy[wiersz] if wiersz < len(self._stopy) else None

    def _stopa_zmieniona(self) -> None:
        s = self._zaznaczona_stopa()
        otwarta = s is not None and s.obowiazuje_do is None
        self._przycisk_zakoncz_stope.setEnabled(otwarta)
        self._przycisk_skoryguj_stope.setEnabled(s is not None)

    def _selekcja_zmieniona(self) -> None:
        u = self._zaznaczona_umowa()
        # „Zakończ umowę…" tylko dla umowy otwartej: zakończona ma już datę
        # końca i usługa by ją odrzuciła. Bramka widoczna przed kliknięciem.
        mozna_zakonczyc = u is not None and u.obowiazuje_do is None
        self._przycisk_zakoncz.setEnabled(mozna_zakonczyc)
        self._przycisk_skoryguj_umowe.setEnabled(u is not None)
        self._przycisk_zwolnienie.setEnabled(u is not None)
        self._przycisk_podstawa_etatu.setEnabled(u is not None)
        self._przycisk_zamknij_podstawe.setEnabled(u is not None)
        self._przycisk_popraw_osobe.setEnabled(u is not None and not self._zajety)
        self._przycisk_fep.setEnabled(u is not None)
        self._przycisk_fep_zakoncz.setEnabled(u is not None)
        if u is None or mozna_zakonczyc:
            self._przycisk_zakoncz.setToolTip("")
        else:
            self._przycisk_zakoncz.setToolTip("Ta umowa ma już datę końca.")
        if u is not None and u.ubezpieczony_id != self._osoba_podstaw:
            self._wczytaj_podstawy(u.ubezpieczony_id)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._przycisk_dodaj_umowe.setEnabled(not zajety)
        self._przycisk_dodaj_stope.setEnabled(not zajety)
        self._przycisk_status_osoby.setEnabled(not zajety)
        self._przycisk_dane_osoby.setEnabled(not zajety)
        self._przycisk_znacznik.setEnabled(not zajety)
        self._przycisk_znacznik_zamknij.setEnabled(not zajety)
        self._przycisk_znacznik_usun.setEnabled(not zajety)
        self._przycisk_zfss.setEnabled(not zajety)
        self._przycisk_zestawienie_pfron.setEnabled(not zajety)
        self._przycisk_zestawienie_zfss.setEnabled(not zajety)
        self._przycisk_iwa.setEnabled(not zajety)
        if zajety:
            self._przycisk_zakoncz.setEnabled(False)
            self._przycisk_skoryguj_umowe.setEnabled(False)
            self._przycisk_zwolnienie.setEnabled(False)
            self._przycisk_podstawa_etatu.setEnabled(False)
            self._przycisk_zamknij_podstawe.setEnabled(False)
            self._przycisk_popraw_podstawe.setEnabled(False)
            self._przycisk_usun_podstawe.setEnabled(False)
            self._przycisk_popraw_osobe.setEnabled(False)
            self._przycisk_fep.setEnabled(False)
            self._przycisk_fep_zakoncz.setEnabled(False)
            self._przycisk_zakoncz_stope.setEnabled(False)
            self._przycisk_skoryguj_stope.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._selekcja_zmieniona()
            self._stopa_zmieniona()
            self._ustaw_stan_podstaw()
            self._zaslona.ukryj()

    # --- akcje ---

    def _dodaj_umowe(self) -> None:
        dialog = _DodajUmoweDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dane = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_UMOWE,
            polecenia.zapisz_umowe_placowa,
            opis=f"Dodanie umowy płacowej: {dane['imie']} {dane['nazwisko']}.",
            **dane,
        )

    def _zakoncz_umowe(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None or u.obowiazuje_do is not None:
            return
        dialog = _ZakonczUmoweDialog(
            f"{u.imie} {u.nazwisko}", u.obowiazuje_od.isoformat(), parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ_UMOWE,
            polecenia.zakoncz_umowe_placowa,
            opis=f"Zakończenie umowy płacowej nr {u.id}.",
            umowa_id=u.id,
            obowiazuje_do_tekst=dialog.data(),
        )

    def _potwierdz_iwa(self) -> None:
        rok, ok = QInputDialog.getText(
            self,
            "Potwierdź ciągłość ZUS-IWA",
            "Rok zakończony (RRRR), za który płatnik był zgłoszony w ZUS nieprzerwanie od 1 stycznia do 31 grudnia "
            "i przez co najmniej 1 dzień w styczniu następnego roku. Potwierdzenie przyjmuje się dopiero po 31 grudnia tego roku:",
        )
        if not ok:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IWA_CIAGLOSC,
            polecenia.potwierdz_ciaglosc_zgloszenia_iwa,
            opis=f"Potwierdzenie ciągłości zgłoszenia ZUS za {rok.strip()}.",
            rok_tekst=rok,
        )

    def _znacznik_fep(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = _ZnacznikFepDialog(u, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_FEP,
            polecenia.ustaw_znacznik_fep,
            opis=f"Znacznik FEP w umowie nr {u.id}.",
            umowa_id=u.id,
            **dialog.dane(),
        )

    def _zakoncz_fep(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = _ZakonczenieFepDialog(u, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_FEP_ZAKONCZ,
            polecenia.zakoncz_znacznik_fep,
            opis=f"Zakończenie FEP w umowie nr {u.id}.",
            umowa_id=u.id,
            **dialog.dane(),
        )

    def _zwolnienie(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = _ZwolnienieArt21Dialog(u, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZWOLNIENIE,
            polecenia.ustaw_zwolnienie_art21_umowy,
            opis=f"Zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie nr {u.id}.",
            umowa_id=u.id,
            **dialog.dane(),
        )

    def _podstawa_etatu(self) -> None:
        # Podstawa z etatu należy do osoby, nie do umowy: identyfikator osoby bierze się
        # z zaznaczonej umowy, bo to ona wskazuje osobę w kartotece.
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = PodstawaEtatuDialog(f"{u.imie} {u.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSTAWA_ETATU,
            polecenia.zapisz_podstawe_etatu,
            opis=f"Podstawa z etatu dla {u.imie} {u.nazwisko} od {dialog.miesiac_od()}.",
            ubezpieczony_id=u.ubezpieczony_id,
            miesiac_od=dialog.miesiac_od(),
            miesiac_do=dialog.miesiac_do(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zaznaczona_podstawa(self) -> PodstawaEtatu | None:
        """Okno podstawy z etatu zaznaczone w tabeli wybranej osoby; bez zaznaczenia `None`."""
        wiersz = self._tabela_podstaw.currentRow()
        if not 0 <= wiersz < len(self._podstawy):
            return None
        return self._podstawy[wiersz]

    def _ustaw_stan_podstaw(self) -> None:
        """„Popraw…” i „Usuń…” działają tylko przy zaznaczonym oknie i bez zajętości ekranu."""
        aktywne = not self._zajety and self._zaznaczona_podstawa() is not None
        self._przycisk_popraw_podstawe.setEnabled(aktywne)
        self._przycisk_usun_podstawe.setEnabled(aktywne)
        self._przycisk_popraw_osobe.setEnabled(not self._zajety and self._zaznaczona_umowa() is not None)

    def _popraw_osobe(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = PoprawOsobeDialog(u.imie, u.nazwisko, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_OSOBE,
            polecenia.popraw_osobe_ubezpieczenia,
            opis=f"Poprawka danych osoby nr {u.ubezpieczony_id}.",
            ubezpieczony_id=u.ubezpieczony_id,
            imie=dialog.imie(),
            nazwisko=dialog.nazwisko(),
        )

    def _popraw_podstawe(self) -> None:
        okno = self._zaznaczona_podstawa()
        if okno is None:
            return
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = PoprawPodstaweEtatuDialog(
            f"{u.imie} {u.nazwisko}, od {okno.miesiac_od} do {okno.miesiac_do or 'nadal'}",
            miesiac_od=okno.miesiac_od,
            miesiac_do=okno.miesiac_do or "",
            kwota=okno.kwota_tekst,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_PODSTAWE_ETATU,
            polecenia.popraw_podstawe_etatu,
            opis=f"Poprawka podstawy z etatu nr {okno.id}.",
            okno_id=okno.id,
            miesiac_od=dialog.miesiac_od(),
            miesiac_do=dialog.miesiac_do(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _usun_podstawe(self) -> None:
        okno = self._zaznaczona_podstawa()
        if okno is None:
            return
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = UsunPodstaweEtatuDialog(
            f"{u.imie} {u.nazwisko}, od {okno.miesiac_od} do {okno.miesiac_do or 'nadal'}, {okno.kwota_tekst} zł",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_PODSTAWE_ETATU,
            polecenia.usun_podstawe_etatu,
            opis=f"Usunięcie podstawy z etatu nr {okno.id}.",
            okno_id=okno.id,
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zamknij_podstawe_etatu(self) -> None:
        # Program nie zgaduje końca okna: ostatni miesiąc podaje właściciel. Ta sama droga co okno profilu.
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = ZamknijPodstaweEtatuDialog(f"{u.imie} {u.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            polecenia.zamknij_podstawe_etatu,
            opis=f"Zamknięcie podstawy z etatu dla {u.imie} {u.nazwisko} na {dialog.miesiac_tekst()}.",
            ubezpieczony_id=u.ubezpieczony_id,
            miesiac_do=dialog.miesiac_tekst(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _status_osoby(self) -> None:
        dialog = _StatusOsobyDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STATUS_OSOBY,
            polecenia.zapisz_status_osoby,
            opis="Zapis statusu osoby: emerytura lub renta, niepełnosprawność.",
            **dialog.dane(),
        )

    def _dane_osoby(self) -> None:
        pesel, ok = QInputDialog.getText(self, "Dane osoby do zgłoszenia", "PESEL osoby w kartotece:")
        if not ok or not pesel.strip():
            return
        # Najpierw odczyt zapisanych danych: pusty formularz nie może skasować zapisanych adresów.
        self._pesel_danych = pesel.strip()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE_OSOBY_STAN,
            polecenia.dane_zgloszenia_osoby_stan,
            opis="Odczyt zapisanych danych osoby do zgłoszenia ZUA i ZZA.",
            pesel_tekst=self._pesel_danych,
        )

    def _pokaz_dane_osoby(self, stan: dict[str, str]) -> None:
        dialog = _DaneZgloszeniaOsobyDialog(self._pesel_danych, stan, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._ustaw_zajety(False)
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE_OSOBY,
            polecenia.zapisz_dane_zgloszenia_osoby,
            opis="Zapis danych osoby do zgłoszenia ZUA i ZZA: nazwisko rodowe, obywatelstwo, kody i adresy.",
            **dialog.dane(),
        )

    def _znacznik(self) -> None:
        dialog = _ZnacznikDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZNACZNIK,
            polecenia.zapisz_znacznik_niepelnosprawnosci,
            opis="Zapis znacznika niepełnosprawności z podstawą.",
            **dialog.dane(),
        )

    def _zamknij_znacznik(self) -> None:
        dialog = _ZnacznikZmianaDialog("Zamknij znacznik niepełnosprawności", z_data=True, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._dane_zapisu = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZNACZNIK_ZAMKNIJ,
            polecenia.zamknij_znacznik_niepelnosprawnosci,
            opis="Zamknięcie znacznika niepełnosprawności ostatnim dniem okna.",
            **dialog.dane(),
        )

    def _usun_znacznik(self) -> None:
        dialog = _ZnacznikZmianaDialog("Usuń błędny znacznik niepełnosprawności", z_data=False, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._dane_zapisu = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZNACZNIK_USUN,
            polecenia.usun_znacznik_niepelnosprawnosci,
            opis="Usunięcie błędnego znacznika niepełnosprawności, ślad w dzienniku.",
            **dialog.dane(),
        )

    def _zfss_dobrowolny(self) -> None:
        dialog = _ZfssDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._dane_zapisu = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZFSS_DOBROWOLNY,
            polecenia.ustaw_zfss_dobrowolny,
            opis="Wybór ZFŚS na wniosek pracodawcy.",
            **dialog.dane(),
        )

    def _zestawienie_pfron(self) -> None:
        dialog = _PfronZestawienieDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZESTAWIENIE_PFRON,
            polecenia.zestawienie_pfron,
            dialog.okres(),
            etaty_wylaczone=dialog.wylaczone(),
            etaty_wylaczone_z_orzeczeniem=dialog.z_orzeczeniem(),
            opis="Zestawienie wpłaty na PFRON.",
        )

    def _zestawienie_zfss(self) -> None:
        dialog = _OkresDialog("Odpis ZFŚS", "Rok:", "RRRR", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not dialog.tekst().isdigit():
            QMessageBox.warning(self, "Zły rok", "Rok to cztery cyfry, np. 2026.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZESTAWIENIE_ZFSS,
            polecenia.zestawienie_zfss,
            int(dialog.tekst()),
            dzisiaj=date.today(),
            opis="Zestawienie odpisu na ZFŚS.",
        )

    def _dodaj_stope(self) -> None:
        dialog = _DodajStopeDialog(zakres=self._zakres_stopy, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_STOPE,
            polecenia.zapisz_stope_wypadkowa,
            opis="Dodanie stopy wypadkowej płatnika.",
            **dialog.dane(),
        )

    def _skoryguj_umowe(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None:
            return
        dialog = _SkorygujUmoweDialog(u, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dane = dialog.dane()
        # Osoba nie wchodzi do korekty: PESEL i imię zostają z kartoteki.
        for klucz in ("imie", "nazwisko", "pesel"):
            dane.pop(klucz, None)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SKORYGUJ_UMOWE,
            polecenia.skoryguj_umowe_placowa,
            opis=f"Korekta umowy płacowej nr {u.id}.",
            umowa_id=u.id,
            **dane,
        )

    def _zakoncz_stope(self) -> None:
        s = self._zaznaczona_stopa()
        if s is None or s.obowiazuje_do is not None:
            return
        dialog = _ZakonczStopeDialog(s.stopa.replace(".", ","), s.obowiazuje_od.isoformat(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ_STOPE,
            polecenia.zakoncz_stope_wypadkowa,
            opis=f"Zakończenie stopy wypadkowej nr {s.id}.",
            stopa_id=s.id,
            obowiazuje_do_tekst=dialog.data(),
        )

    def _skoryguj_stope(self) -> None:
        s = self._zaznaczona_stopa()
        if s is None:
            return
        dialog = _DodajStopeDialog(zakres=self._zakres_stopy, parent=self)
        dialog.setWindowTitle("Skoryguj stopę wypadkową")
        dialog._od.setText(s.obowiazuje_od.isoformat())
        dialog._do.setText(s.obowiazuje_do.isoformat() if s.obowiazuje_do else "")
        dialog._stopa.setText(s.stopa.replace(".", ","))
        dialog._podstawa.setText(s.podstawa)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SKORYGUJ_STOPE,
            polecenia.skoryguj_stope_wypadkowa,
            opis=f"Korekta stopy wypadkowej nr {s.id}.",
            stopa_id=s.id,
            **dialog.dane(),
        )
