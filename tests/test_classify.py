from news.classify import AREAS, parse


def test_parse_filtra_areas_e_locais_invalidos():
    assert parse({"areas": ["esportes", "inventada", "esportes"], "locais": ["sp", "XX"]}) == (["esportes"], ["SP"])


def test_parse_limita_a_duas_areas_e_tem_fallback():
    assert parse({"areas": list(AREAS)[:4]})[0] == list(AREAS)[:2]
    assert parse({"areas": ["nada"]}) == (["cotidiano"], [])
