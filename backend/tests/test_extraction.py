from app.services.extraction import extract, extract_people


def test_rooftop_rescue_is_high_life_threat():
    e = extract("Five people trapped on a rooftop, water rising fast, please help")
    assert e.incident_type == "rescue"
    assert e.people == 5
    assert e.life >= 0.9
    assert e.urgency > 0.5


def test_bridge_collapse_is_isolation_not_life():
    e = extract("The bridge has collapsed, our village is cut off")
    assert e.incident_type == "infrastructure"
    assert e.isolation == 1.0
    assert e.life < 0.5


def test_farmland_flooding_is_low_signal():
    e = extract("Floodwater is entering the farmland, minor so far")
    assert e.incident_type == "flood"
    assert e.life == 0.0
    assert e.urgency == 0.0


def test_people_counts():
    assert extract_people("12 people on the roof") == 12
    assert extract_people("three children are missing") == 3
    assert extract_people("2 families stranded") == 8
    assert extract_people("water everywhere") == 0


def test_medical_and_supplies_classification():
    med = extract("Two people are injured and bleeding, need an ambulance")
    assert med.incident_type == "medical"
    assert med.people == 2
    assert med.life >= 0.9

    sup = extract("No clean food or shelter available in the camp")
    assert sup.incident_type == "supplies"
    assert sup.urgency > 0.0


def test_unrecognised_text_defaults_to_other():
    e = extract("Checking status update from sector four")
    assert e.incident_type == "other"
    assert e.people == 0
    assert e.life == 0.0
    assert e.urgency == 0.0
    assert e.isolation == 0.0
