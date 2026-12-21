from app.pipeline.precision_engine import HIGH, LOW, MEDIUM, downgrade, upgrade


def test_upgrade_downgrade_clamp():
    assert upgrade(HIGH) == HIGH
    assert downgrade(LOW) == LOW
    assert upgrade(LOW) == MEDIUM
    assert downgrade(HIGH) == MEDIUM


def test_upgrade_medium_reaches_high():
    assert upgrade(MEDIUM) == HIGH


def test_downgrade_medium_reaches_low():
    assert downgrade(MEDIUM) == LOW
