"""Panel „Plik XML PIT-36L za rok” na ekranie Podatki.

Przycisk woła `polecenia.zapisz_xml_pit36l` na wątku roboczym — tę samą
funkcję co CLI `podatki pit36l-xml --rok`. Okno niczego nie liczy i nie
składa XML: pokazuje wynik usługi, czyli ścieżkę zapisanego pliku, jego
SHA-256 i wydruk kontrolny (`polecenia.wydruk_kontrolny_xml_pit36l`, ten sam
tekst co w konsoli). Odmowa (`podatki.zeznanie_nieobslugiwane`, brak klucza w
config.toml, rok bez wzoru) wraca wyjątkiem domenowym: router błędów pokazuje
jedno okno, a panel zostawia ten sam komunikat pod przyciskiem. Pod wynikiem
i pod odmową stoi zdanie, że plik do urzędu wysyła właściciel sam.

Panel ma własną powłokę (`PowlokaEkranu`), żeby odpowiedzi nie mieszały się z
kolejką rewizji ekranu (patrz `dialogi.PowlokaEkranu`), i sam czyści się przy
przełączeniu podmiotu.

Wysyłka testowa pliku (F-C) żyje w ekranie Podatki: `plik_gotowy` niesie wynik
`zapisz_xml_pit36l` po każdym udanym zapisie, `plik_uniewazniony` mówi, że
ostatni plik przestał być aktualny (nowy zapis w toku, odmowa, zmiana
podmiotu), a `dodaj_akcje(widget)` dokłada przycisk obok „Plik XML PIT-36L za
rok”. Ostatni wynik leży w `ostatni_plik`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.stan_aplikacji import dolna_granica_roku
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy

if TYPE_CHECKING:
    from decimal import Decimal

    from eliczydlo.uslugi.podatki import ZeznaniePit36LXml

_POL_XML_PIT36L = "podatki_pit36l_xml"
_POL_PROG_KOREKTY = "podatki_pit36l_xml_prog_korekty"

_ZDANIE_PUSTE = (
    "Plik powstaje po kliknięciu: program zapisuje zeznanie PIT-36L za wybrany rok "
    "jako XML wzoru z CRD, sprawdza go schematem XSD i pokazuje wydruk kontrolny."
)

_ZDANIE_NIEAKTUALNE = (
    "Wpłaty się zmieniły: plik XML i wydruk są nieaktualne. Zapisz plik ponownie przed wysyłką."
)

#: Napis pola przed odpowiedzią usługi o próg. Kwota dochodzi, gdy usługa ją poda.
_NAPIS_UZASADNIENIA_BEZ_PROGU = "Uzasadnienie korekty (przy nadpłacie ponad próg z art. 81 § 2b OP)"


def _napis_uzasadnienia(prog: Decimal) -> str:
    return f"Uzasadnienie korekty (przy nadpłacie ponad {formatuj_kwote(prog)} zł)"


class PanelXmlPit36l(QGroupBox):
    """Grupa „Plik XML zeznania PIT-36L” z wyborem roku, przyciskiem,
    komunikatem (sukces albo odmowa), ścieżką, SHA-256 i wydrukiem."""

    #: Wynik `polecenia.zapisz_xml_pit36l` po udanym zapisie pliku.
    plik_gotowy = Signal(object)
    #: Ostatni plik przestał być aktualny: nowy zapis w toku (usługa może
    #: oznaczyć poprzedni plik jako `.nieaktualny`), odmowa albo `wyczysc`.
    plik_uniewazniony = Signal()

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        rok_domyslny: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Plik XML zeznania PIT-36L", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self.ostatni_plik: ZeznaniePit36LXml | None = None

        self._selektor_rok = QSpinBox()
        self._selektor_rok.setRange(dolna_granica_roku(rok_domyslny), 2100)
        self._selektor_rok.setValue(rok_domyslny)
        self._przycisk = QPushButton("Plik XML PIT-36L za rok")
        self._przycisk.setObjectName("pit36l_xml_przycisk")
        # Korekta złożonego zeznania (CelZlozenia 2). Uzasadnienie jest wymagane
        # przy nadpłacie ponad próg z art. 81 § 2b OP; usługa to sprawdza.
        self._korekta = QCheckBox("Korekta złożonego zeznania")
        self._korekta.setObjectName("pit36l_xml_korekta")
        self._uzasadnienie = QLineEdit()
        self._uzasadnienie.setObjectName("pit36l_xml_uzasadnienie")
        self._uzasadnienie.setPlaceholderText(_NAPIS_UZASADNIENIA_BEZ_PROGU)

        # Rząd zawija elementy na wąskim oknie, zamiast rozpychać panel do sumy ich szerokości.
        self._uklad_akcji = RzadZawijany()
        self._uklad_akcji.addWidget(QLabel("Rok:"))
        self._uklad_akcji.addWidget(self._selektor_rok)
        self._uklad_akcji.addWidget(self._korekta)
        self._uklad_akcji.addWidget(self._uzasadnienie)
        self._uklad_akcji.addWidget(self._przycisk)
        self._uklad_akcji.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("pit36l_xml_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._sciezka = QLabel()
        self._sciezka.setObjectName("pit36l_xml_sciezka")
        self._sciezka.setWordWrap(True)
        self._sciezka.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sha256 = QLabel()
        self._sha256.setObjectName("pit36l_xml_sha256")
        self._sha256.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("pit36l_xml_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(220)

        # Pod komunikatem, zawsze (sukces, odmowa i stan wyjściowy).
        self._zdanie_wysylka = QLabel(polecenia.ZDANIE_WYSYLKA_XML_PIT36L)
        self._zdanie_wysylka.setObjectName("pit36l_xml_wysylka_wlasciciela")
        self._zdanie_wysylka.setWordWrap(True)

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML PIT-36L")
        self._otworz_plik.setObjectName("pit36l_xml_otworz_plik")

        uklad = QVBoxLayout(self)
        uklad.addLayout(self._uklad_akcji)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._zdanie_wysylka)
        uklad.addWidget(self._sciezka)
        uklad.addWidget(self._sha256)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        self._pokaz_wynik(False)

        self._przycisk.clicked.connect(self._zapisz_plik)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.wynik_gotowy.connect(self._wynik_progu)
        self._watek.router_bledow.zarejestruj(_POL_XML_PIT36L, self._blad)

    def dodaj_akcje(self, widget: QWidget) -> None:
        """Kolejny przycisk obok „Plik XML PIT-36L za rok” (wysyłka testowa)."""
        self._uklad_akcji.addWidget(widget)

    def ustaw_rok(self, rok: int) -> None:
        """Rok z nagłówka. Zmiana roku zdejmuje wynik poprzedniego roku."""
        if rok == self._selektor_rok.value():
            return
        self._selektor_rok.setRange(dolna_granica_roku(rok), 2100)
        self._selektor_rok.setValue(rok)
        self.wyczysc()

    def odswiez(self) -> None:
        """Zleca odczyt progu z art. 81 § 2b OP, który wchodzi do napisu pola uzasadnienia.

        Wołane z `EkranPodatki.odswiez`, a nie z konstruktora: kontekst powłoki
        dopiero wtedy jest wpięty w okno, więc podmiot się nie zamraża."""
        self._kontekst.wyslij(
            self._watek, _POL_PROG_KOREKTY, polecenia.pobierz_prog_uzasadnienia_korekty
        )

    def _wynik_progu(self, id_polecenia: object, prog: Decimal) -> None:
        if id_polecenia != _POL_PROG_KOREKTY or not self._kontekst.przyjmij(id_polecenia):
            return
        self._uzasadnienie.setPlaceholderText(_napis_uzasadnienia(prog))

    def uniewaznij(self) -> None:
        """Zmiana ewidencji wpłat: ostatni plik i wydruk nie odpowiadają już kwotom. Znikają, a wysyłka
        testowa wyłącza się przez `plik_uniewazniony`; przycisk zapisu pozostaje włączony."""
        self.ostatni_plik = None
        self.plik_uniewazniony.emit()
        self._komunikat.setText(_ZDANIE_NIEAKTUALNE)
        self._pokaz_wynik(False)

    def wyczysc(self) -> None:
        """Stan jak tuż po zbudowaniu — też po przełączeniu podmiotu, żeby
        wydruk jednej firmy nie wisiał pod nazwą drugiej. Przycisk wraca do
        stanu włączonego (zaległa odpowiedź zostanie odrzucona przez
        powłokę, więc nikt inny by go nie odblokował)."""
        self.ostatni_plik = None
        self.plik_uniewazniony.emit()
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._sciezka.setVisible(widoczny)
        self._sha256.setVisible(widoczny)
        self._wydruk.setVisible(widoczny)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _zapisz_plik(self) -> None:
        rok = self._selektor_rok.value()
        self._przycisk.setEnabled(False)
        # Zapis może zastąpić albo unieważnić poprzedni plik: do wyniku nie wysyłamy starego.
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self.plik_uniewazniony.emit()
        self._kontekst.wyslij(
            self._watek,
            _POL_XML_PIT36L,
            polecenia.zapisz_xml_pit36l,
            rok,
            opis=f"Plik XML zeznania PIT-36L za {rok}",
            cel_zlozenia=2 if self._korekta.isChecked() else 1,
            uzasadnienie=self._uzasadnienie.text().strip() or None,
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: ZeznaniePit36LXml) -> None:
        if id_polecenia != _POL_XML_PIT36L:
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self.ostatni_plik = wynik
        self._komunikat.setText(
            "Plik zapisany i zwalidowany schematem XSD. Sprawdź wydruk kontrolny poniżej."
        )
        plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)
        self._sciezka.setText(f"Plik: {plik}")
        self._otworz_plik.ustaw_plik(wynik.sciezka)
        self._sha256.setText(f"SHA-256: {wynik.sha256}")
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_xml_pit36l(wynik))
        self._pokaz_wynik(True)
        self.plik_gotowy.emit(wynik)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self.ostatni_plik = None
        self.plik_uniewazniony.emit()
        # Notatki usługi (np. o poprzednim pliku zmienionym na „.nieaktualny”).
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        self._komunikat.setText(f"Plik XML nie powstał. {wyjatek}{notatki}")
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        pokaz_blad_domenowy(self, wyjatek)
