"""Ekran „Centrum systemu > Ustawienia firmy".

## Dlaczego „Zapisz zmiany" nie zapisuje pliku

`uslugi.ustawienia.zapisz_dane_firmy` CELOWO nie dotyka `config.toml` —
ten sam precedens co `core.sekrety.zaszyfruj_haslo_p12` dla
`secrets.toml` (plik należy do właściciela, bywa edytowany ręcznie,
zawiera komentarze będące dokumentacją decyzji; automatyczne nadpisanie
ryzykowałoby ich utratę przy awarii w połowie zapisu). Usługa zamiast
tego: waliduje datę obowiązywania przeciw zamkniętym miesiącom, zostawia
ślad w dzienniku zdarzeń i zwraca gotowy tekst TOML do ręcznego
wklejenia (`WynikZapisu.do_recznego_wklejenia`). Ten ekran pokazuje ten
tekst wprost — nigdy nie udaje, że plik został zapisany.

Ekran pokazuje osiem pól z `config.toml`, które trafiają do faktur i
deklaracji: dane rejestrowe (nazwa, NIP, REGON, adres), status VAT, kod
urzędu skarbowego, e-mail i PKD. Formy prawnej nie zmienia się tutaj.

## Zdanie o zakresie zależy od formy prawnej

Zdanie pod nagłówkiem mówi, które pola są pokazane i dlaczego innych
nie ma. Jednoosobowa działalność nie ma KRS ani kapitału zakładowego.
Spółka je ma, ale trzyma w sekcji `[spolka]` w `config.toml`, której
ten ekran nie zapisuje — to brak programu, nie właściwość podmiotu, i
tak jest nazwany."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.ustawienia import DaneFirmy, WynikZapisu, ZmianaUstawienia, klucz_emaila

_POL_DANE = "centrum_ustawienia_firmy_dane"
_POL_ZAPISZ = "centrum_ustawienia_firmy_zapisz"
_POL_ZMIANA = "centrum_ustawienia_firmy_zmiana_danych"

#: (etykieta, klucz `config.toml` w notacji "sekcja.pole", pole `DaneFirmy`)
#: — najpierw dane rejestrowe i adres, potem pola podatkowe.
_POLA: tuple[tuple[str, str, str], ...] = (
    ("Nazwa firmy", "firma.nazwa", "nazwa"),
    ("NIP", "firma.nip", "nip"),
    ("REGON", "firma.regon", "regon"),
    ("Adres siedziby", "firma.adres", "adres"),
    ("Status podatnika VAT", "dzialalnosc.status_vat", "status_vat"),
    ("Kod urzędu skarbowego", "jpk.kod_urzedu_skarbowego", "kod_urzedu_skarbowego"),
    ("E-mail kontaktowy", "podatnik.email", "email"),
    ("PKD", "firma.pkd", "pkd"),
)

#: Klucz pola, które NIE jest polem wolnotekstowym: kod urzędu skarbowego
#: wybiera się z wykazu (`podatki.urzedy`, plik MF z `[sciezki] xsd`),
#: bo wpisany z ręki kod spoza wykazu odmawia dopiero przy pierwszym JPK
#: albo przelewie (`uslugi.ustawienia._sprawdz_kody_urzedow` sprawdza
#: dopiero zapis).
_KLUCZ_KODU_URZEDU = "jpk.kod_urzedu_skarbowego"

_BRAK_W_CONFIG = "Nie ustawiono w config.toml"

#: Zdanie o zakresie pól — po jednym na formę prawną.
#: Słownik, a nie `if`, i po `forma_prawna`, a nie po
#: `rodzaj_ksiegi`: mowa o KRS i CIT, czyli o cechach formy prawnej
#: podmiotu, nie o tym, jaką księgę prowadzi. Brakująca forma prawna ma
#: wywalić `KeyError` przy budowie ekranu, a nie dobrać zdanie na chybił
#: trafił — to ta sama zasada, co odmowa `Konfiguracja.forma_prawna`.
_ZAKRES_POL: dict[str, str] = {
    "jdg": (
        "Pokazane są pola z config.toml, które trafiają do faktur i deklaracji: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "Jednoosobowa działalność nie ma KRS ani kapitału zakładowego, "
        "a formy prawnej nie zmienia się na tym ekranie."
    ),
    "sp_zoo": (
        "Pokazane są pola z config.toml, które ten ekran umie zapisać: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "KRS, kapitał zakładowy i organ zatwierdzający spółki są w sekcji "
        "[spolka] w config.toml i zmienia się je tam ręcznie."
    ),
    "sp_cywilna": (
        "Pokazane są pola z config.toml, które ten ekran umie zapisać: "
        "dane rejestrowe, status VAT, kod urzędu skarbowego, e-mail i PKD. "
        "Spółka cywilna nie ma KRS ani kapitału zakładowego; wspólników i ich udziały prowadzi ekran wspólników spółki."
    ),
}


class _PotwierdzZapisDialog(QDialog):
    """Ostrzeżenie widoczne cały czas + lista zmian z datą obowiązywania
    + przycisk nazwany czynnością + domyślny fokus na „Anuluj": zmiana
    danych rejestrowych zmienia treść przyszłych faktur i deklaracji,
    więc potwierdzenie wymienia pola i datę obowiązywania."""

    def __init__(
        self, zmiany: tuple[ZmianaUstawienia, ...], obowiazuje_od: str, parent=None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Potwierdź zmianę danych firmy")

        ostrzezenie = QLabel(
            "<b>Ta zmiana wpływa na treść PRZYSZŁYCH faktur i deklaracji.</b><br>"
            "Program NIE zapisze config.toml sam — po potwierdzeniu dostaniesz "
            "gotowy tekst do ręcznego wklejenia (plik należy do właściciela)."
        )
        ostrzezenie.setWordWrap(True)

        lista = QLabel(
            f"<b>Obowiązuje od: {obowiazuje_od}</b><br>"
            + "<br>".join(
                f"{z.klucz}: „{z.z_wartosci or _BRAK_W_CONFIG}” → „{z.na_wartosc}”"
                for z in zmiany
            )
        )
        lista.setWordWrap(True)

        try:
            przyszla = date.fromisoformat(obowiazuje_od) > date.today()
        except ValueError:
            przyszla = False
        # Program nie czeka do daty obowiązywania: wartość działa od wklejenia, więc data z przyszłości to
        # pozorne opóźnienie. Ostrzeżenie osobno, bo właściciel może je przeoczyć w liście zmian.
        ostrzezenie_daty = QLabel(
            "<b>Data w przyszłości:</b> program nie czeka do tego dnia. Wartość zacznie działać od chwili "
            "wklejenia i ponownego uruchomienia programu."
        )
        ostrzezenie_daty.setWordWrap(True)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz zmiany")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(lista)
        if przyszla:
            uklad.addWidget(ostrzezenie_daty)
        uklad.addWidget(przyciski)


class _DoRecznegoWklejeniaDialog(QDialog):
    """Wynik zapisu — TEKST DO SKOPIOWANIA, nigdy komunikat udający, że
    plik został zapisany (patrz docstring modułu)."""

    def __init__(self, wynik: WynikZapisu, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wklej ręcznie do config.toml")

        info = QLabel(
            f"Program NIE zapisał pliku {wynik.sciezka_pliku}. Skopiuj poniższy "
            "tekst i wklej go ręcznie do właściwych sekcji config.toml."
        )
        info.setWordWrap(True)

        # Data „Obowiązuje od” nie trafia do tekstu, więc program nie rozdziela wartości według dat.
        wazne = QLabel(
            "<b>Program nie zapisuje daty „Obowiązuje od”.</b> Wpisane wartości działają od chwili wklejenia "
            "i ponownego uruchomienia programu, także dla dokumentów za wcześniejsze miesiące, które program "
            "wygeneruje później. Wklej je więc dopiero od dnia podanego jako „Obowiązuje od”."
        )
        wazne.setWordWrap(True)

        self._tekst = QPlainTextEdit(wynik.do_recznego_wklejenia)
        self._tekst.setReadOnly(True)

        przycisk_kopiuj = QPushButton("Kopiuj do schowka")
        przycisk_kopiuj.clicked.connect(self._kopiuj)
        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.clicked.connect(self.accept)

        pasek = QHBoxLayout()
        pasek.addWidget(przycisk_kopiuj)
        pasek.addStretch()
        pasek.addWidget(przycisk_zamknij)

        uklad = QVBoxLayout(self)
        uklad.addWidget(info)
        uklad.addWidget(wazne)
        uklad.addWidget(self._tekst)
        uklad.addLayout(pasek)

    def _kopiuj(self) -> None:
        from PySide6.QtWidgets import QApplication

        schowek = QApplication.clipboard()
        if schowek is not None:
            schowek.setText(self._tekst.toPlainText())


class EkranCentrumUstawieniaFirmy(QWidget):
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

        self._naglowek = naglowek_ekranu("Centrum systemu — Ustawienia firmy")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Tryb zdalny bez połączenia: dane firmy są w configu serwera.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad ekranem; ten ekran wczyta się wtedy sam."
        )

        self._info_zakres = QLabel(_ZAKRES_POL[cfg.forma_prawna])
        self._info_zakres.setWordWrap(True)

        self._dane_biezace: DaneFirmy | None = None
        self._pola: dict[str, QLineEdit] = {}
        #: Kod urzędu poza `self._pola`: to QComboBox, nie QLineEdit, a
        #: `clear()` na comboboxie USUWAŁBY wpisy wykazu zamiast czyścić
        #: wybór (patrz `_podmiot_zmieniony`).
        self._combo_kodu_urzedu = self._zbuduj_combo_kodu_urzedu(cfg)
        #: Indeks tymczasowego wpisu „kod spoza wykazu" w comboboxie
        #: (kod podstawiony ręcznie do config.toml), `-1` gdy go nie ma.
        self._indeks_kodu_spoza_wykazu = -1
        #: Klucz e-maila zależy od formy prawnej (`klucz_emaila`), reszta pól jest stała z `_POLA`.
        self._pozycje = tuple(
            (etykieta, klucz_emaila(cfg) if atrybut == "email" else klucz, atrybut)
            for etykieta, klucz, atrybut in _POLA
        )
        formularz = QFormLayout()
        for etykieta, klucz, _atrybut in self._pozycje:
            if klucz == _KLUCZ_KODU_URZEDU:
                formularz.addRow(f"{etykieta}:", self._combo_kodu_urzedu)
                continue
            pole = QLineEdit()
            self._pola[klucz] = pole
            formularz.addRow(f"{etykieta}:", pole)

        self._pole_obowiazuje_od = QLineEdit()
        self._pole_obowiazuje_od.setPlaceholderText("RRRR-MM-DD")
        formularz.addRow("Obowiązuje od:", self._pole_obowiazuje_od)

        self._przycisk_zapisz = QPushButton("Zapisz zmiany")
        self._przycisk_zapisz.setProperty("rola", "glowny")
        self._przycisk_anuluj = QPushButton("Anuluj")
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_zapisz)
        pasek.addWidget(self._przycisk_anuluj)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        karta = Karta("Dane rejestrowe firmy")
        karta.dodaj(self._info_zakres)
        pojemnik_formularz = QWidget()
        pojemnik_formularz.setLayout(formularz)
        karta.dodaj(pojemnik_formularz)
        pojemnik_pasek = QWidget()
        pojemnik_pasek.setLayout(pasek)
        karta.dodaj(pojemnik_pasek)

        # Zmiana danych w CEIDG i NIP-8 dotyczy JDG; spółka zgłasza zmiany do KRS.
        self._zmiana_jdg = not prowadzi_ksiegi_handlowe(cfg)
        self._pole_dzien_zmiany = QLineEdit()
        self._pole_dzien_zmiany.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_zmiana = QPushButton("Zapisz dzień zmiany")
        karta_zmiany = Karta("Zmiana danych w CEIDG i NIP-8")
        karta_zmiany.dodaj(
            napis_zawijany(
                f"Zmianę danych zgłasza się wnioskiem o zmianę wpisu w CEIDG w ciągu {rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, date.today())} dni od zmiany; "
                "ten wniosek aktualizuje też dane zgłoszenia NIP. Wpisz dzień zmiany: program pokaże termin "
                "w skrzynce pracy."
            )
        )
        karta_zmiany.dodaj(self._pole_dzien_zmiany)
        karta_zmiany.dodaj(self._przycisk_zmiana)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(self._banner_polaczenia)
        uklad_tresci.addWidget(karta)
        if self._zmiana_jdg:
            uklad_tresci.addWidget(karta_zmiany)
        uklad_tresci.addStretch()

        # Wysokość (pomiar z nałożonym `styl.arkusz`): osiem
        # pól formularza + pasek akcji, z QSS, dają `minimumSizeHint`
        # wysokości > 681 px (budżet stosu ekranów przy oknie 820 px) —
        # ten sam powód i to samo lekarstwo co `screens/kontrahenci.py`:
        # obszar przewijania zamiast żądania pełnej wysokości treści od
        # okna nadrzędnego.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_zapisz.clicked.connect(self._zapisz)
        self._przycisk_zmiana.clicked.connect(self._zapisz_zmiane_danych)
        self._przycisk_anuluj.clicked.connect(self._anuluj)
        self._przycisk_odswiez.clicked.connect(self.odswiez)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_DANE, self._blad)
        router.zarejestruj(_POL_ZAPISZ, self._blad)
        router.zarejestruj(_POL_ZMIANA, self._blad)

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_DANE, polecenia.pobierz_dane_firmy)

    def _zbuduj_combo_kodu_urzedu(self, cfg: Konfiguracja) -> QComboBox:
        """Lista wyboru kodu z wykazu urzędów skarbowych: PIERWSZA opcja
        pusta („nie ustawiono w config.toml"), dalej wpisy wykazu w kolejności
        kodów. Czyszczenie pola musi być JAWNĄ opcją, nie usuwaniem wpisu z
        configu — pusty `config.toml` to ustawienie niepełne, które program
        i tak odmówi przy pierwszym JPK (`Konfiguracja.kod_urzedu_skarbowego`)."""
        combo = QComboBox()
        combo.addItem(_BRAK_W_CONFIG, userData="")
        for wpis in podatki_urzedy.wykaz_dla(cfg):
            combo.addItem(f"{wpis.kod} — {wpis.nazwa}", userData=wpis.kod)
        combo.setCurrentIndex(0)
        return combo

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """`config.toml` jest ZWIĄZANY z procesem (jeden proces = jeden
        podmiot, ), więc dane firmy formalnie się
        tu nie zmieniają — pola są mimo to czyszczone NATYCHMIAST, żeby
        nie zostawić na ekranie edycji rozpoczętej dla poprzedniego
        podmiotu.

        `_ustaw_zajety(False)`:
        bez tego, zlecenie w locie w chwili
        przełączenia zostawiało `_przycisk_zapisz`/`_przycisk_anuluj`/
        `_przycisk_odswiez` wyłączone NA ZAWSZE — zaległa odpowiedź ginie
        w `przyjmij` w `_wynik_gotowy`/`_blad`, nic już ich nie
        odblokuje."""
        self._dane_biezace = None
        for pole in self._pola.values():
            pole.clear()
        self._pokaz_kod_urzedu("")
        self._banner_polaczenia.hide()
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._banner_polaczenia.hide()
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPISZ:
            self._ustaw_zajety(False)
            dialog = _DoRecznegoWklejeniaDialog(wynik, parent=self)  # type: ignore[arg-type]
            dialog.exec()
            self.odswiez()
        elif id_polecenia == _POL_ZMIANA:
            self._ustaw_zajety(False)
            self._pole_dzien_zmiany.clear()
            QMessageBox.information(
                self,
                "Zapisano",
                f"Wpisano zmianę danych. Termin {rejestr_regul.liczba_tekst(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, date.today())} dni od zmiany jest w skrzynce pracy.",
            )

    def _pokaz_dane(self, dane: DaneFirmy) -> None:
        self._dane_biezace = dane
        for etykieta, klucz, atrybut in self._pozycje:
            wartosc = getattr(dane, atrybut)
            if klucz == _KLUCZ_KODU_URZEDU:
                self._pokaz_kod_urzedu(wartosc)
                continue
            self._pola[klucz].setText(wartosc)
            self._pola[klucz].setPlaceholderText(_BRAK_W_CONFIG)
        self._pole_obowiazuje_od.setText(date.today().isoformat())

    def _pokaz_kod_urzedu(self, kod: str) -> None:
        """Pokazuje kod z configu na liście wyboru. Kod podstawiony ręcznie
        do config.toml może być SPOZA wykazu: wtedy dostaje tymczasowy wpis
        z adnotacją, bo ekran ma pokazywać stan configu uczciwie, a nie
        udawać wyboru z listy, którego nie ma. Zapis takiego kodu i tak
        odmawia (`uslugi.ustawienia._sprawdz_kody_urzedow`), a pole bez
        zmiany nie trafia w ogóle do zapisu."""
        combo = self._combo_kodu_urzedu
        if self._indeks_kodu_spoza_wykazu >= 0:
            combo.removeItem(self._indeks_kodu_spoza_wykazu)
            self._indeks_kodu_spoza_wykazu = -1
        indeks = combo.findData(kod)
        if indeks >= 0:
            combo.setCurrentIndex(indeks)
            return
        combo.addItem(f"{kod} — kod spoza wykazu", userData=kod)
        self._indeks_kodu_spoza_wykazu = combo.count() - 1
        combo.setCurrentIndex(self._indeks_kodu_spoza_wykazu)

    def _kod_urzedu_nowa(self) -> str:
        kod = self._combo_kodu_urzedu.currentData()
        return str(kod) if kod else ""

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_zapisz.setEnabled(not zajety)
        self._przycisk_anuluj.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy`
        # wyżej ma tę zapadkę, `_blad` jej nie miała — błąd zaległego
        # zlecenia (z podmiotu, który właściciel już opuścił) pokazywałby
        # okno komunikatu opisujące podmiot, który nie jest już na
        # ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_DANE and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _zapisz_zmiane_danych(self) -> None:
        try:
            dzien = date.fromisoformat(self._pole_dzien_zmiany.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Zły dzień", "Podaj dzień zmiany danych w postaci RRRR-MM-DD.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZMIANA,
            polecenia.zapisz_zmiane_danych_podmiotu,
            dzien,
            opis=f"Zmiana danych w CEIDG i NIP-8 z dnia {dzien.isoformat()}.",
        )

    def _anuluj(self) -> None:
        if self._dane_biezace is not None:
            self._pokaz_dane(self._dane_biezace)

    def _zmiany(self) -> tuple[ZmianaUstawienia, ...]:
        dane = self._dane_biezace
        if dane is None:
            return ()
        obowiazuje_od = self._pole_obowiazuje_od.text().strip()
        zmiany = []
        for _etykieta, klucz, atrybut in self._pozycje:
            wartosc_obecna = getattr(dane, atrybut)
            if klucz == _KLUCZ_KODU_URZEDU:
                wartosc_nowa = self._kod_urzedu_nowa()
            else:
                wartosc_nowa = self._pola[klucz].text().strip()
            if wartosc_nowa != wartosc_obecna:
                zmiany.append(
                    ZmianaUstawienia(
                        klucz=klucz,
                        z_wartosci=wartosc_obecna,
                        na_wartosc=wartosc_nowa,
                        obowiazuje_od=obowiazuje_od,
                    )
                )
        return tuple(zmiany)

    def _zapisz(self) -> None:
        zmiany = self._zmiany()
        if not zmiany:
            QMessageBox.information(self, "Brak zmian", "Nie wprowadzono żadnych zmian.")
            return
        obowiazuje_od = self._pole_obowiazuje_od.text().strip()
        if not obowiazuje_od:
            QMessageBox.warning(
                self, "Brak daty", "Podaj datę obowiązywania zmian (RRRR-MM-DD)."
            )
            return

        dialog = _PotwierdzZapisDialog(zmiany, obowiazuje_od, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Potwierdzone: zmiana danych rejestrowych zmienia
        # treść przyszłych faktur i deklaracji.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ,
            polecenia.zapisz_ustawienia_firmy,
            zmiany,
            obowiazuje_od_tekst=obowiazuje_od,
            opis=(
                "Zmiana danych rejestrowych firmy: "
                + ", ".join(z.klucz for z in zmiany)
                + f" (obowiązuje od {obowiazuje_od})."
            ),
        )
