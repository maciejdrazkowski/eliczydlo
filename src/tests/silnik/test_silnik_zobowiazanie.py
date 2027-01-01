from datetime import date
from decimal import Decimal

from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.zobowiazanie import Zobowiazanie


def test_zobowiazanie_bez_trzech_ostatnich_pol_ma_w_nich_none() -> None:
    termin = Termin(
        klucz="pit.zaliczka_termin",
        nazwa="Termin wpłaty zaliczki",
        najwczesniej=None,
        dzien_ustawowy=date(2027, 1, 20),
        dzien=date(2027, 1, 20),
        podstawy=(),
    )
    zobowiazanie = Zobowiazanie(
        klucz="pit.zaliczka",
        nazwa="Zaliczka na PIT",
        kwota=Decimal("1500.00"),
        termin=termin,
        encja="zaliczka_pit",
        encja_id="2027-01",
    )
    assert zobowiazanie.zostalo is None
    assert zobowiazanie.zalatwiono is None
    assert zobowiazanie.powod_braku_kwoty is None
