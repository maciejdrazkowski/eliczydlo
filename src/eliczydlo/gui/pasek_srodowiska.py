"""Pasek środowiska KSeF — widoczny STALE pod menu (
planu: "Środowisko widoczne stale w pasku tytułu okna i na kolorowym
pasku pod menu, produkcja w odmiennym kolorze. Nie ma stanu aplikacji,
w którym nie widać, gdzie się jest").

Ten widget nie decyduje, jakie jest środowisko — dostaje nazwę
(`"test"`/`"prod"`) z `gui.stan_aplikacji.StanAplikacji` i tylko ją
pokazuje. Kolor produkcji jest czerwony (ryzykowne — wysyłka
nieodwracalna), test zielony — dobór kolorów jest decyzją UI, nie regułą
księgową.

## Dlaczego ten pasek ZOSTAJE, mimo że makieta go nie rysuje

Makiety nowego GUI zastępują ten pasek małą plakietką „KSeF TEST" w
prawym górnym rogu. Przebudowa wizualna plakietkę DOKŁADA
(`powloka.NaglowekAplikacji.pigulka_srodowiska`), ale paska NIE
zabiera. Trzy powody, w kolejności wagi:

1. **Plakietka mówi mniej niż pasek.** Napis „KSeF TEST" nazywa
   środowisko. Pasek nazywa SKUTEK: „żadna wysyłka stąd nie trafia do
   prawdziwego KSeF". To zdanie jest całym powodem, dla którego
   planu wymaga widocznego środowiska — właściciel ma wiedzieć nie tyle
   „gdzie jestem", ile „co się stanie, jak kliknę Wyślij". Skrócenie do
   dziewięciu znaków kasuje właśnie tę część.
2. **Plakietka konkuruje, pasek nie.** W pasku górnym makiety stoi obok
   siebie sześć elementów; plakietka jest jednym z nich i przegrywa z
   nimi o uwagę. Pasek na całą szerokość nie konkuruje z niczym. Wymóg
   brzmi „nie ma stanu aplikacji, w którym nie widać, gdzie się jest", a
   nie „gdzieś na ekranie jest o tym napisane".
3. **Same makiety nie są tu zgodne.** `01-pulpit.png` rysuje plakietkę
   zieloną, `05-rozliczenie-miesiaca.png` i `06-eliczydlo-kpir.png` —
   bursztynową, przy tym samym środowisku TEST. Element, który na trzech
   obrazach ma dwa różne kolory, nie był w tych makietach nośnikiem
   gwarancji; był ozdobą paska górnego.

Plakietka i pasek pokazują więc to samo dwa razy. Ta redundancja jest
celowa i idzie w stronę BEZPIECZNĄ: dla środowiska produkcyjnego oba
elementy robią się czerwone naraz. Gdyby kiedyś zapadła decyzja, że
pasek ma zniknąć, musi jej towarzyszyć inne miejsce na zdanie o skutku —
sama plakietka go nie zastąpi.

## Dlaczego kolory idą przez arkusz, a nie przez `setStyleSheet`

Poprzednia wersja składała `setStyleSheet(f"background-color: {kolor};
color: white; ...")` w tym module. Działało, ale `white` było kolorem
zapisanym poza `styl.py` — dokładnie tym, czego zakazuje zapadka
`test_zero_hex_poza_styl_py`, tylko zapisanym słowem zamiast hexem, więc
przez nią przechodziło. Teraz moduł ustawia wyłącznie WŁAŚCIWOŚĆ
`srodowisko`, a kolory dokłada `styl.qss`."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

from eliczydlo.gui import styl

#: Nazwy środowisk używane jako wartość właściwości Qt `srodowisko` — te
#: same, które `styl.qss` ma w selektorach `[srodowisko="..."]`. Zmiana
#: po jednej stronie bez drugiej gasi kolor paska po cichu; pilnuje tego
#: test w `test_gui_pasek_srodowiska.py`.
SRODOWISKO_TEST = "test"
SRODOWISKO_PROD = "prod"

#: Zielony (bezpieczne) i czerwony (produkcja, wysyłka nieodwracalna) —
#: tokeny `styl.SUKCES`/`styl.BLAD`, przyjęte dopiero PO sprawdzeniu, że
#: biały tekst na obu ma kontrast ≥4,5:1. Przeliczone dla
#: obecnej palety: **5,58:1** na `SUKCES` i **6,47:1** na `BLAD` (poprzednia
#: paleta dawała 5,24:1 i 5,27:1 — obecna jest więc lepsza na obu).
#:
#: Świadomie NIE są to warianty `*_WYPELNIENIE`, mimo że nazwa
#: podpowiadałaby je przy pasku: `SUKCES_WYPELNIENIE` ma z białym napisem
#: 3,96:1, czyli POD progiem AA. Czytelność tego paska jest ważniejsza od
#: wierności odcieniowi arkusza makiet — gdyby spadła poniżej progu, ten
#: moduł miał zostać wyłączony z migracji. Same wartości wstawia arkusz;
#: te dwie stałe zostają jako udokumentowany ślad, że wybór był mierzony.
_KOLOR_TEST = styl.SUKCES
_KOLOR_PROD = styl.BLAD

_OPIS = {
    "test": "ŚRODOWISKO: TEST (ksef-test.mf.gov.pl) — żadna wysyłka stąd nie trafia do prawdziwego KSeF",
    "prod": "ŚRODOWISKO: PRODUKCJA — wysyłki są NIEODWRACALNE",
}


class PasekSrodowiska(QLabel):
    def __init__(self, srodowisko: str, parent=None) -> None:
        super().__init__(parent)
        self.setProperty("rola", "pasek-srodowiska")
        self.setAlignment(self._wyrownanie())
        # Wysokość zawsze niska i stała, niezależnie od tego, ile miejsca
        # zajmuje ekran POD paskiem (raport wizualny, wada 2: na ekranach
        # o krótkiej treści — np. `screens/niegotowy.py` — pasek bez tej
        # polityki rozciągał się do ~270px, bo `QVBoxLayout` w
        # `okno_glowne.py` oddawał mu wolne miejsce, którego krótki ekran
        # nie chciał). `Fixed` w pionie wymusza użycie `sizeHint`
        # (tekst + padding), więc pasek nigdy nie rośnie ponad potrzebę.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        # Wysokość PODANA, nie wyliczona z tekstu
        # (`layout_px.environment_bar_height`). `Fixed` wyżej broniło już
        # przed puchnięciem paska na krótkich ekranach, ale zostawiało go
        # przy wysokości wyliczonej z `sizeHint`, czyli zależnej od kroju i
        # skalowania czcionki SYSTEMU. Element, który jest gwarancją
        # (patrz docstring modułu), nie ma prawa mieć wysokości zależnej od
        # ustawień pulpitu — na maszynie ze skalowaniem 150% pasek rósłby
        # kosztem treści ekranu pod nim.
        self.setFixedHeight(styl.WYSOKOSC_PASKA_SRODOWISKA)
        self.ustaw_srodowisko(srodowisko)

    @staticmethod
    def _wyrownanie():
        return Qt.AlignmentFlag.AlignCenter

    def ustaw_srodowisko(self, srodowisko: str) -> None:
        """Nieznana nazwa środowiska jest malowana jak PRODUKCJA, nie jak
        test. Kierunek tej domyślności jest celowy: pomyłka „produkcja
        wygląda na test" kończy się nieodwracalną wysyłką, pomyłka
        odwrotna kończy się niepotrzebnym niepokojem."""
        znane = srodowisko if srodowisko in _OPIS else SRODOWISKO_PROD
        self.setText(_OPIS.get(srodowisko, f"ŚRODOWISKO: {srodowisko.upper()}"))
        self.setProperty("srodowisko", znane)
        # Selektor po właściwości nie przeliczy się sam — patrz
        # `powloka._przemaluj` i docstring tamtego modułu.
        styl_widgetu = self.style()
        styl_widgetu.unpolish(self)
        styl_widgetu.polish(self)


def tytul_okna(nazwa_firmy: str, srodowisko: str) -> str:
    """Tytuł głównego okna — wymaga środowiska widocznego
    RÓWNIEŻ w pasku tytułu, nie tylko na pasku pod menu."""
    return f"{nazwa_firmy} — księgowość [{srodowisko.upper()}]"
