from stories_yggdrasil_osc.app import personal_armament_text

def test_abyssal_personal_armament_projection():
    kit = dict(weapon="Katana", plating="Cradle Plating", bound=True, active=True,
               bonuses={"atk": 46, "def": 10, "res": 6})
    profile = {"personal_kit": kit}
    assert personal_armament_text(profile) == "Soulbound Katana · Cradle Plating · Bound · ATK +46 / DEF +10 / RES +6"
    assert personal_armament_text(profile, player_mode=False) == ""
    assert personal_armament_text({}) == ""
    assert personal_armament_text({"personal_kit": dict(kit, weapon="Rifle")}) == ""
    assert personal_armament_text({"personal_kit": dict(kit, active=False, bonuses={"atk":0,"def":0,"res":0})}).endswith("Inactive")
