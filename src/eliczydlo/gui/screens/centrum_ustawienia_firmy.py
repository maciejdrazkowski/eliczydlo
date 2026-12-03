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

Pola bez odpowiednika w `config.toml` z makiety `24` (forma prawna, KRS,
CIT, numeracja dokumentów, powiadomienia, domyślne rachunki) NIE są tu
budowane.

## Zdanie o zakresie zależy od formy prawnej 

Wcześniej stało tu i na ekranie, że pola z makiety „nie dotyczą tej
firmy (JDG na PIT-36L)". Po to zdanie jest prawdziwe DLA PODMIOTU JDG
i fałszywe dla spółki: spółka ma formę prawną, ma KRS i płaci CIT —
makieta `24` opisuje właśnie ją. Macierz („uwaga wtórna")
mówi wprost, że zdanie ma zostać UZALEŻNIONE od formy prawnej, a nie
skasowane — bo dla JDG dalej jest prawdą i dalej tłumaczy, czemu tych
pól nie widać.

Dla spółki zdanie mówi więc co innego: pola brakuje nie dlatego, że jej
nie dotyczą, tylko dlatego, że `config.toml` nie ma jeszcze na nie
miejsca. To jest brak programu, nie właściwość podmiotu, i tak ma być
nazwany."""

from __future__ import annotations

from PySide6.QtWidgets import (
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
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ustawienia import DaneFirmy, WynikZapisu, ZmianaUstawienia

_POL_DANE = "centrum_ustawienia_firmy_dane"
_POL_ZAPISZ = "centrum_ustawienia_firmy_zapisz"

#: (etykieta, klucz `config.toml` w notacji "sekcja.pole", pole `DaneFirmy`)
#: — kolejność jak w kontrakcie, sekcja „Dane rejestrowe" + „Adresy".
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

_BRAK_W_CONFIG = "Nie ustawiono w config.toml"

# Zdanie o zakresie pól — po jednym na formę prawną ( 
#: Słownik, a nie `if`, i po `forma_prawna`, a nie po
#: `rodzaj_ksiegi`: mowa o KRS i CIT, czyli o cechach formy prawnej
#: podmiotu, nie o tym, jaką księgę prowadzi. Brakująca forma prawna ma
#: wywalić `KeyError` przy budowie ekranu, a nie dobrać zdanie na chybił
#: trafił — to ta sama zasada, co odmowa `Konfiguracja.forma_prawna`.
_ZAKRES_POL: dict[str, str] = {
    "jdg": (
        "Pokazane są wyłącznie pola mające dziś odpowiednik w config.toml — "
        "forma prawna, KRS, numeracja dokumentów i powiadomienia z makiety "
        "nie dotyczą tej firmy (JDG na PIT-36L)."
    ),
    "sp_zoo": (
        "Pokazane są wyłącznie pola, które ten ekran umie dziś zapisać. "
        "Spółki DOTYCZĄ też KRS, kapitał zakładowy i organ zatwierdzający — "
        "te siedzą w sekcji [spolka] w config.toml i zmienia się je tam "
        "ręcznie. Numeracja dokumentów i powiadomienia z makiety nie mają "
        "odpowiednika w config.toml w ogóle."
    ),
}


class _PotwierdzZapisDialog(QDialog):
    """Ostrzeżenie widoczne cały czas + lista zmian z datą obowiązywania
    + przycisk nazwany czynnością + domyślny fokus na „Anuluj" (kontrakt,
    „Akcje": „TAK — zmiana danych rejestrowych zmienia treść przyszłych
    faktur i deklaracji; potwierdzenie ma wymieniać pola i datę
    obowiązywania")."""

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
        formularz = QFormLayout()
        for etykieta, klucz, _atrybut in _POLA:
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

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(self._banner_polaczenia)
        uklad_tresci.addWidget(karta)
        uklad_tresci.addStretch()

        # Dług (pomiar fundamentu, `styl.arkusz` nałożony): osiem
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
        self._przycisk_anuluj.clicked.connect(self._anuluj)
        self._przycisk_odswiez.clicked.connect(self.odswiez)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_DANE, self._blad)
        router.zarejestruj(_POL_ZAPISZ, self._blad)

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_DANE, polecenia.pobierz_dane_firmy)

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

    def _pokaz_dane(self, dane: DaneFirmy) -> None:
        self._dane_biezace = dane
        for etykieta, klucz, atrybut in _POLA:
            wartosc = getattr(dane, atrybut)
            self._pola[klucz].setText(wartosc)
            self._pola[klucz].setPlaceholderText(_BRAK_W_CONFIG)
        from datetime import date

        self._pole_obowiazuje_od.setText(date.today().isoformat())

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

    def _anuluj(self) -> None:
        if self._dane_biezace is not None:
            self._pokaz_dane(self._dane_biezace)

    def _zmiany(self) -> tuple[ZmianaUstawienia, ...]:
        dane = self._dane_biezace
        if dane is None:
            return ()
        obowiazuje_od = self._pole_obowiazuje_od.text().strip()
        zmiany = []
        for _etykieta, klucz, atrybut in _POLA:
            wartosc_obecna = getattr(dane, atrybut)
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
        # TAK — kontrakt, „Akcje": zmiana danych rejestrowych zmienia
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
