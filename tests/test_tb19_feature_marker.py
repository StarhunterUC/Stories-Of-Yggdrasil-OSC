from stories_yggdrasil_osc.avatar_compatibility import UnityAvatarCompatibility

def marker():
    m = UnityAvatarCompatibility()
    for name, value in (
        ("SoY_UnityToolPresent", True), ("SoY_UnityToolMajor", 0),
        ("SoY_UnityToolMinor", 5), ("SoY_UnityToolPatch", 11),
        ("SoY_UnityToolTB", 18), ("SoY_UnityToolTBRevision", 2),
        ("SoY_ProtocolVersion", 21), ("SoY_UnitySchemaValid", True),
    ):
        m.observe_parameter(name,value)
    return m

def test_legacy_beacon_preserves_explicit_version_not_feature():
    m = marker()
    m.observe_parameter("SoY_UnityMarkerBeacon",121)
    assert m.tool_version == "v0.5.11 TB18.2"
    assert not m.paired_feature_ready(1)

def test_feature_needs_alternation_and_expires():
    m = marker()
    m.observe_paired_feature(191,1)
    assert not m.paired_feature_ready(1)
    m.observe_paired_feature(191,2)
    assert not m.paired_feature_ready(2)
    m.observe_paired_feature(192,3)
    assert m.paired_feature_ready(3)
    assert not m.paired_feature_ready(10)
    m.observe_paired_feature(191,10)
    assert not m.paired_feature_ready(10)
    m.observe_paired_feature(192,12)
    assert m.paired_feature_ready(12)
    m.reset("new")
    assert not m.paired_feature_ready(12)

def test_invalid_schema_and_zero_feature_reset():
    m = marker()
    m.observe_paired_feature(191,1)
    m.observe_paired_feature(192,2)
    m.observe_paired_feature(0,3)
    assert not m.paired_feature_ready(3)
    m.observe_paired_feature(191,4)
    m.observe_paired_feature(192,5)
    m.observe_parameter("SoY_UnitySchemaValid",False)
    assert not m.paired_feature_ready(5)
