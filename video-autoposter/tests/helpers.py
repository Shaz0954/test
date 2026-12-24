import copy as _copy

from autoposter.common import load_config

HOOKS = ["Wait for the wheel...", "Your M3 is missing this", "Stock interiors are boring",
         "Would you run this?", "POV: grip done right"]
TITLES = ["BMW M3 Alcantara Wheel Upgrade", "Carbon Fibre Steering Wheel, Fitted", "This M3 Cabin Needed Help",
          "Rate This Interior Mod", "Before And After: G80 Wheel"]
TIKTOK = ["Be honest, one to ten?", "Tell me the factory one felt this good. I'll wait.", "Boring cabins are a choice",
          "Tag somebody whose wheel is peeling", "Hands never leaving nine and three again"]
INSTA = ["Full alcantara, wrapped by hand.\nDM us", "Carbon up top, grip at the sides.\nSend a message to start yours. DM us",
         "The part you touch every single drive should feel special.\nDM us",
         "Original buttons, brand new feel, zero compromise.\nDM us", "Swipe your thumbs across this one.\nDM us"]
YT = ["A closer look at an alcantara and carbon wheel in the M3.", "How a flat-bottom upgrade changes the whole cockpit.",
      "We swapped the tired original for something sharper.", "Subscribe if you would daily this setup.",
      "Old versus new, side by side in thirty seconds."]


def good_copy():
    tags = lambda n, p: ["#BMW", "#M3", "#CarMods", f"#{p}{'abcde'[n]}", f"#Wheel{'abcde'[n]}"]
    return _copy.deepcopy({"versions": [{
        "hook": HOOKS[n],
        "tiktok": {"caption": TIKTOK[n], "hashtags": tags(n, "tt")},
        "instagram": {"caption": INSTA[n], "hashtags": tags(n, "ig")},
        "youtube": {"title": TITLES[n], "caption": YT[n], "hashtags": tags(n, "yt")},
    } for n in range(5)]})


def config():
    return load_config()
