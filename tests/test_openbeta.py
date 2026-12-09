from openbeta import area_queries, flatten, name_score, normalize, rank

AREAS = [
    {
        "uuid": "a1", "area_name": "B. El Capitan", "pathTokens": ["USA", "California", "Yosemite", "B. El Capitan"],
        "metadata": {"lat": 37.73, "lng": -119.63},
        "climbs": [],
        "children": [
            {
                "pathTokens": ["USA", "California", "Yosemite", "B. El Capitan", "2. Southwest Face"],
                "metadata": {"lat": 37.73, "lng": -119.64},
                "climbs": [
                    {"uuid": "nose", "name": "The Nose", "fa": "Harding 1958", "length": -1,
                     "grades": {"yds": "5.9"}, "type": {"trad": True, "aid": True}, "metadata": {"lat": None}},
                    {"uuid": "nose2", "name": "The Nose", "fa": "", "length": -1,
                     "grades": {"yds": "5.9"}, "type": {"trad": True}, "metadata": {}},
                    {"uuid": "salathe", "name": "Salathé Wall", "fa": "", "length": 900,
                     "grades": {"yds": "5.9"}, "type": {"trad": True}, "metadata": {"lat": 37.74, "lng": -119.64}},
                ],
                "children": [],
            }
        ],
    },
    {
        "uuid": "a2", "area_name": "El Capitan", "pathTokens": ["USA", "Idaho", "El Capitan"],
        "metadata": {"lat": 43.9, "lng": -114.9},
        "climbs": [{"uuid": "ping", "name": "Ping Ridge", "fa": "", "length": -1, "grades": {"yds": "5.7"},
                    "type": {"trad": True}, "metadata": {}}],
        "children": [],
    },
]


def test_normalize_and_score():
    assert normalize("The Nose!") == "nose"
    assert normalize("Salathé  Wall") == "salathe wall"
    assert name_score("the nose", "The Nose") == 1.0
    assert name_score("Midnight Lightning", "Midnight Lightning SDS") > 0.8
    assert name_score("The Nose", "Ping Ridge") < 0.5


def test_flatten_dedupes_and_inherits_area_location():
    climbs = flatten(AREAS)
    noses = [c for c in climbs if c.name == "The Nose"]
    assert len(noses) == 1
    assert noses[0].lat == 37.73 and noses[0].where == "California > Yosemite > B. El Capitan > 2. Southwest Face"
    assert noses[0].types == ["trad", "aid"] and noses[0].length_m is None


def test_rank_puts_the_named_climb_first_and_drops_unrelated():
    ranked = rank(flatten(AREAS), "The Nose", "El Capitan, Yosemite")
    assert ranked[0].uuid == "nose"
    assert all(c.name != "Ping Ridge" for c in ranked)


def test_area_queries_split_hints():
    assert area_queries("The Nose", "El Capitan, Yosemite") == ["El Capitan", "Yosemite", "The Nose"]
    assert area_queries("Midnight Lightning", "") == ["Midnight Lightning"]
    # The climber's own words work as a hint too: "The Nose on El Capitan" names the area.
    assert area_queries("The Nose", "The Nose on El Capitan") == ["The Nose", "El Capitan"]
