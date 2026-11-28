#!/usr/bin/env python3
"""
Generates audited, canonical Box Set Profiles for Star Trek (TNG, DS9, Voyager).
Saves to backend/data/boxsets/
"""
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "backend" / "data" / "boxsets"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# -------------------------------------------------------------
# Helper to build standard 4-ep discs
# -------------------------------------------------------------
def make_4ep_disc(start_ep, titles):
    return [
        {"index": i, "episode": start_ep + i, "title": titles[i]}
        for i in range(len(titles))
    ]

# -------------------------------------------------------------
# 1. Star Trek: The Next Generation Profile
# -------------------------------------------------------------
tng_profile = {
    "series_name": "Star Trek: The Next Generation",
    "aliases": ["TNG", "STNG", "NEXTGEN", "STAR TREK THE NEXT GENERATION", "STAR TREK TNG"],
    "label_patterns": [
        r"^(?:STNG|TNG)[_S\s]*(\d+)[_D\s]*(\d+)$",
        r"^STNGD?(\d+)$"
    ],
    "seasons": {
        "1": {
            "1": [
                {"index": 0, "episode": 1, "title": "Encounter at Farpoint", "min_duration": 4800},
                {"index": 1, "episode": 2, "title": "The Naked Now", "min_duration": 2200},
                {"index": 2, "episode": 3, "title": "Code of Honor", "min_duration": 2200}
            ],
            "2": make_4ep_disc(4, ["The Last Outpost", "Where No One Has Gone Before", "Lonely Among Us", "Justice"]),
            "3": make_4ep_disc(8, ["The Battle", "Hide and Q", "Haven", "The Big Goodbye"]),
            "4": make_4ep_disc(12, ["Datalore", "Angel One", "11001001", "Too Short a Season"]),
            "5": make_4ep_disc(16, ["When the Bough Breaks", "Home Soil", "Coming of Age", "Heart of Glory"]),
            "6": make_4ep_disc(20, ["The Arsenal of Freedom", "Symbiosis", "Skin of Evil", "We'll Always Have Paris"]),
            "7": [
                {"index": 0, "episode": 24, "title": "Conspiracy"},
                {"index": 1, "episode": 25, "title": "The Neutral Zone"}
            ]
        },
        "2": {
            "1": make_4ep_disc(1, ["The Child", "Where Silence Has Lease", "Elementary, Dear Data", "The Outrageous Okona"]),
            "2": make_4ep_disc(5, ["Loud as a Whisper", "The Schizoid Man", "Unnatural Selection", "A Matter of Honor"]),
            "3": make_4ep_disc(9, ["The Measure of a Man", "The Dauphin", "Contagion", "The Royale"]),
            "4": make_4ep_disc(13, ["Time Squared", "The Icarus Factor", "Pen Pals", "Q Who"]),
            "5": make_4ep_disc(17, ["Samaritan Snare", "Up the Long Ladder", "Manhunt", "The Emissary"]),
            "6": [
                {"index": 0, "episode": 21, "title": "Peak Performance"},
                {"index": 1, "episode": 22, "title": "Shades of Gray"}
            ]
        },
        "3": {
            "1": make_4ep_disc(1, ["Evolution", "The Ensigns of Command", "The Survivors", "Who Watches the Watchers"]),
            "2": make_4ep_disc(5, ["The Bonding", "Booby Trap", "The Enemy", "The Price"]),
            "3": make_4ep_disc(9, ["The Vengeance Factor", "The Defector", "The Hunted", "The High Ground"]),
            "4": make_4ep_disc(13, ["Deja Q", "A Matter of Perspective", "Yesterday's Enterprise", "The Offspring"]),
            "5": make_4ep_disc(17, ["Sins of the Father", "Allegiance", "Captain's Holiday", "Tin Man"]),
            "6": make_4ep_disc(21, ["Hollow Pursuits", "The Most Toys", "Sarek", "Ménage à Troi"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Transfigurations"},
                {"index": 1, "episode": 26, "title": "The Best of Both Worlds, Part I"}
            ]
        },
        "4": {
            "1": make_4ep_disc(1, ["The Best of Both Worlds, Part II", "Family", "Brothers", "Suddenly Human"]),
            "2": make_4ep_disc(5, ["Remember Me", "Legacy", "Reunion", "Future Imperfect"]),
            "3": make_4ep_disc(9, ["Final Mission", "The Loss", "Data's Day", "The Wounded"]),
            "4": make_4ep_disc(13, ["Devil's Due", "Clues", "First Contact", "Galaxy's Child"]),
            "5": make_4ep_disc(17, ["Night Terrors", "Identity Crisis", "The Nth Degree", "Qpid"]),
            "6": make_4ep_disc(21, ["The Drumhead", "Half a Life", "The Host", "The Mind's Eye"]),
            "7": [
                {"index": 0, "episode": 25, "title": "In Theory"},
                {"index": 1, "episode": 26, "title": "Redemption, Part I"}
            ]
        },
        "5": {
            "1": make_4ep_disc(1, ["Redemption, Part II", "Darmok", "Ensign Ro", "Silicon Avatar"]),
            "2": make_4ep_disc(5, ["Disaster", "The Game", "Unification, Part I", "Unification, Part II"]),
            "3": make_4ep_disc(9, ["A Matter of Time", "New Ground", "Hero Worship", "Violations"]),
            "4": make_4ep_disc(13, ["The Masterpiece Society", "Conundrum", "Power Play", "Ethics"]),
            "5": make_4ep_disc(17, ["The Outcast", "Cause and Effect", "The First Duty", "Cost of Living"]),
            "6": make_4ep_disc(21, ["The Perfect Mate", "Imaginary Friend", "I, Borg", "The Next Phase"]),
            "7": [
                {"index": 0, "episode": 25, "title": "The Inner Light"},
                {"index": 1, "episode": 26, "title": "Time's Arrow, Part I"}
            ]
        },
        "6": {
            "1": make_4ep_disc(1, ["Time's Arrow, Part II", "Realm of Fear", "Man of the People", "Relics"]),
            "2": make_4ep_disc(5, ["Schisms", "True Q", "Rascals", "A Fistful of Datas"]),
            "3": make_4ep_disc(9, ["The Quality of Life", "Chain of Command, Part I", "Chain of Command, Part II", "Ship in a Bottle"]),
            "4": make_4ep_disc(13, ["Aquiel", "Face of the Enemy", "Tapestry", "Birthright, Part I"]),
            "5": make_4ep_disc(17, ["Birthright, Part II", "Starship Mine", "Lessons", "The Chase"]),
            "6": make_4ep_disc(21, ["Frame of Mind", "Suspicions", "Rightful Heir", "Second Chances"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Timescape"},
                {"index": 1, "episode": 26, "title": "Descent, Part I"}
            ]
        },
        "7": {
            "1": make_4ep_disc(1, ["Descent, Part II", "Liaisons", "Interface", "Gambit, Part I"]),
            "2": make_4ep_disc(5, ["Gambit, Part II", "Phantasms", "Dark Page", "Attached"]),
            "3": make_4ep_disc(9, ["Force of Nature", "Inheritance", "Parallels", "The Pegasus"]),
            "4": make_4ep_disc(13, ["Homeward", "Sub Rosa", "Lower Decks", "Thine Own Self"]),
            "5": make_4ep_disc(17, ["Masks", "Eye of the Beholder", "Genesis", "Journey's End"]),
            "6": make_4ep_disc(21, ["Firstborn", "Bloodlines", "Emergence", "Preemptive Strike"]),
            "7": [
                {"index": 0, "episode": 25, "title": "All Good Things...", "min_duration": 4800}
            ]
        }
    }
}

# -------------------------------------------------------------
# 2. Star Trek: Deep Space Nine Profile
# -------------------------------------------------------------
ds9_profile = {
    "series_name": "Star Trek: Deep Space Nine",
    "aliases": ["DS9", "STDS9", "DEEP SPACE NINE", "STAR TREK DEEP SPACE NINE", "STAR TREK DS9"],
    "label_patterns": [
        r"^(?:DS9|STDS9)[_S\s]*(\d+)[_D\s]*(\d+)$"
    ],
    "seasons": {
        "1": {
            "1": [
                {"index": 0, "episode": 1, "title": "Emissary", "min_duration": 4800},
                {"index": 1, "episode": 2, "title": "Past Prologue", "min_duration": 2200},
                {"index": 2, "episode": 3, "title": "A Man Alone", "min_duration": 2200}
            ],
            "2": make_4ep_disc(4, ["Babel", "Captive Pursuit", "Q-Less", "Dax"]),
            "3": make_4ep_disc(8, ["The Passenger", "Move Along Home", "The Nagus", "Vortex"]),
            "4": make_4ep_disc(12, ["Battle Lines", "The Storyteller", "Progress", "If Wishes Were Horses"]),
            "5": make_4ep_disc(16, ["The Forsaken", "Dramatis Personae", "Duet", "In the Hands of the Prophets"]),
            "6": []  # Special Features disc
        },
        "2": {
            "1": make_4ep_disc(1, ["The Homecoming", "The Circle", "The Siege", "Invasive Procedures"]),
            "2": make_4ep_disc(5, ["Cardassians", "Melora", "Rules of Acquisition", "Necessary Evil"]),
            "3": make_4ep_disc(9, ["Second Sight", "Sanctuary", "Rivals", "The Alternate"]),
            "4": make_4ep_disc(13, ["Armageddon Game", "Whispers", "Paradise", "Shadowplay"]),
            "5": make_4ep_disc(17, ["Playing God", "Profit and Loss", "Blood Oath", "The Maquis, Part I"]),
            "6": make_4ep_disc(21, ["The Maquis, Part II", "The Wire", "Crossover", "The Collaborator"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Tribunal"},
                {"index": 1, "episode": 26, "title": "The Jem'Hadar"}
            ]
        },
        "3": {
            "1": make_4ep_disc(1, ["The Search, Part I", "The Search, Part II", "The House of Quark", "Equilibrium"]),
            "2": make_4ep_disc(5, ["Second Skin", "The Abandoned", "Civil Defense", "Meridian"]),
            "3": make_4ep_disc(9, ["Defiant", "Fascination", "Past Tense, Part I", "Past Tense, Part II"]),
            "4": make_4ep_disc(13, ["Life Support", "Heart of Stone", "Destiny", "Prophet Motive"]),
            "5": make_4ep_disc(17, ["Visionary", "Distant Voices", "Through the Looking Glass", "Improbable Cause"]),
            "6": make_4ep_disc(21, ["The Die is Cast", "Explorers", "Family Business", "Shakaar"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Facets"},
                {"index": 1, "episode": 26, "title": "The Adversary"}
            ]
        },
        "4": {
            "1": [
                {"index": 0, "episode": 1, "title": "The Way of the Warrior", "min_duration": 4800},
                {"index": 1, "episode": 2, "title": "The Visitor", "min_duration": 2200},
                {"index": 2, "episode": 3, "title": "Hippocratic Oath", "min_duration": 2200}
            ],
            "2": make_4ep_disc(4, ["Indiscretion", "Rejoined", "Starship Down", "Little Green Men"]),
            "3": make_4ep_disc(8, ["The Sword of Kahless", "Our Man Bashir", "Homefront", "Paradise Lost"]),
            "4": make_4ep_disc(12, ["Crossfire", "Return to Grace", "Sons of Mogh", "Bar Association"]),
            "5": make_4ep_disc(16, ["Accession", "Rules of Engagement", "Hard Time", "Shattered Mirror"]),
            "6": make_4ep_disc(20, ["The Muse", "For the Cause", "To the Death", "The Quickening"]),
            "7": [
                {"index": 0, "episode": 24, "title": "Body Parts"},
                {"index": 1, "episode": 25, "title": "Broken Link"}
            ]
        },
        "5": {
            "1": make_4ep_disc(1, ["Apocalypse Rising", "The Ship", "Looking for par'Mach in All the Wrong Places", "...Nor the Battle to the Strong"]),
            "2": make_4ep_disc(5, ["The Assignment", "Trials and Tribble-ations", "Let He Who is Without Sin...", "Things Past"]),
            "3": make_4ep_disc(9, ["The Ascent", "Rapture", "The Darkness and the Light", "The Begotten"]),
            "4": make_4ep_disc(13, ["For the Uniform", "In Purgatory's Shadow", "By Inferno's Light", "Doctor Bashir, I Presume"]),
            "5": make_4ep_disc(17, ["A Simple Investigation", "Business as Usual", "Ties of Blood and Water", "Ferengi Love Songs"]),
            "6": make_4ep_disc(21, ["Soldiers of the Empire", "Children of Time", "Blaze of Glory", "Empok Nor"]),
            "7": [
                {"index": 0, "episode": 25, "title": "In the Cards"},
                {"index": 1, "episode": 26, "title": "Call to Arms"}
            ]
        },
        "6": {
            "1": make_4ep_disc(1, ["A Time to Stand", "Rocks and Shoals", "Sons and Daughters", "Behind the Lines"]),
            "2": make_4ep_disc(5, ["Favor the Bold", "Sacrifice of Angels", "You Are Cordially Invited", "Resurrection"]),
            "3": make_4ep_disc(9, ["Statistical Probabilities", "The Magnificent Ferengi", "Waltz", "Who Mourns for Morn?"]),
            "4": make_4ep_disc(13, ["Far Beyond the Stars", "One Little Ship", "Honor Among Thieves", "Change of Heart"]),
            "5": make_4ep_disc(17, ["Wrongs Darker Than Death or Night", "Inquisition", "In the Pale Moonlight", "His Way"]),
            "6": make_4ep_disc(21, ["The Reckoning", "Valiant", "Profit and Lace", "Time's Orphan"]),
            "7": [
                {"index": 0, "episode": 25, "title": "The Sound of Her Voice"},
                {"index": 1, "episode": 26, "title": "Tears of the Prophets"}
            ]
        },
        "7": {
            "1": make_4ep_disc(1, ["Image in the Sand", "Shadows and Symbols", "Afterimage", "Take Me Out to the Holosuite"]),
            "2": make_4ep_disc(5, ["Chrysalis", "Treachery, Faith and the Great River", "Once More Unto the Breach", "The Siege of AR-558"]),
            "3": make_4ep_disc(9, ["Covenant", "It's Only a Paper Moon", "Prodigal Daughter", "The Emperor's New Cloak"]),
            "4": make_4ep_disc(13, ["Field of Fire", "Chimera", "Badda-Bing, Badda-Bang", "Inter Arma Enim Silent Leges"]),
            "5": make_4ep_disc(17, ["Penumbra", "'Til Death Do Us Part", "Strange Bedfellows", "The Changing Face of Evil"]),
            "6": make_4ep_disc(21, ["When It Rains...", "Tacking Into the Wind", "Extreme Measures", "The Dogs of War"]),
            "7": [
                {"index": 0, "episode": 25, "second_episode": 26, "title": "What You Leave Behind", "min_duration": 4800}
            ]
        }
    }
}

# -------------------------------------------------------------
# 3. Star Trek: Voyager Profile
# -------------------------------------------------------------
voyager_profile = {
    "series_name": "Star Trek: Voyager",
    "aliases": ["VOYAGER", "VOY", "STAR TREK VOYAGER"],
    "label_patterns": [
        r"^(?:VOY|VOYAGER)[_S\s]*(\d+)[_D\s]*(\d+)$"
    ],
    "seasons": {
        "1": {
            "1": [
                {"index": 0, "episode": 1, "title": "Caretaker", "min_duration": 4800},
                {"index": 1, "episode": 2, "title": "Parallax", "min_duration": 2200},
                {"index": 2, "episode": 3, "title": "Time and Again", "min_duration": 2200}
            ],
            "2": make_4ep_disc(4, ["Phage", "The Cloud", "Eye of the Needle", "Ex Post Facto"]),
            "3": make_4ep_disc(8, ["Emanations", "Prime Factors", "State of Flux", "Heroes and Demons"]),
            "4": make_4ep_disc(12, ["Cathexis", "Faces", "Jetrel", "Learning Curve"]),
            "5": []  # Special Features disc
        },
        "2": {
            "1": make_4ep_disc(1, ["The 37's", "Initiations", "Projections", "Elogium"]),
            "2": make_4ep_disc(5, ["Non Sequitur", "Twisted", "Parturition", "Persistence of Vision"]),
            "3": make_4ep_disc(9, ["Tattoo", "Cold Fire", "Maneuvers", "Resistance"]),
            "4": make_4ep_disc(13, ["Prototype", "Alliances", "Threshold", "Meld"]),
            "5": make_4ep_disc(17, ["Dreadnought", "Death Wish", "Lifesigns", "Investigations"]),
            "6": make_4ep_disc(21, ["Deadlock", "Innocence", "The Thaw", "Tuvix"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Resolutions"},
                {"index": 1, "episode": 26, "title": "Basics, Part I"}
            ]
        },
        "3": {
            "1": make_4ep_disc(1, ["Basics, Part II", "Flashback", "The Chute", "The Swarm"]),
            "2": make_4ep_disc(5, ["False Profits", "Remember", "Sacred Ground", "Future's End, Part I"]),
            "3": make_4ep_disc(9, ["Future's End, Part II", "Warlord", "The Q and the Grey", "Macrocosm"]),
            "4": make_4ep_disc(13, ["Fair Trade", "Alter Ego", "Coda", "Blood Fever"]),
            "5": make_4ep_disc(17, ["Unity", "Darkling", "Rise", "Favorite Son"]),
            "6": make_4ep_disc(21, ["Before and After", "Real Life", "Distant Origin", "Displaced"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Worst Case Scenario"},
                {"index": 1, "episode": 26, "title": "Scorpion, Part I"}
            ]
        },
        "4": {
            "1": make_4ep_disc(1, ["Scorpion, Part II", "The Gift", "Day of Honor", "Nemesis"]),
            "2": make_4ep_disc(5, ["Revulsion", "The Raven", "Scientific Method", "Year of Hell, Part I"]),
            "3": make_4ep_disc(9, ["Year of Hell, Part II", "Random Thoughts", "Concerning Flight", "Mortal Coil"]),
            "4": make_4ep_disc(13, ["Waking Moments", "Message in a Bottle", "Hunters", "Prey"]),
            "5": make_4ep_disc(17, ["Retrospect", "The Killing Game, Part I", "The Killing Game, Part II", "Vis à Vis"]),
            "6": make_4ep_disc(21, ["The Omega Directive", "Unforgettable", "Living Witness", "Demon"]),
            "7": [
                {"index": 0, "episode": 25, "title": "One"},
                {"index": 1, "episode": 26, "title": "Hope and Fear"}
            ]
        },
        "5": {
            "1": make_4ep_disc(1, ["Night", "Drone", "Extreme Risk", "In the Flesh"]),
            "2": make_4ep_disc(5, ["Once Upon a Time", "Timeless", "Infinite Regress", "Nothing Human"]),
            "3": make_4ep_disc(9, ["Thirty Days", "Counterpoint", "Latent Image", "Bride of Chaotica!"]),
            "4": [
                {"index": 0, "episode": 13, "title": "Gravity"},
                {"index": 1, "episode": 14, "title": "Bliss"},
                {"index": 2, "episode": 15, "title": "Dark Frontier", "min_duration": 4800}
            ],
            "5": make_4ep_disc(16, ["The Disease", "Course: Oblivion", "The Fight", "Think Tank"]),
            "6": make_4ep_disc(20, ["Juggernaut", "Someone to Watch Over Me", "11:59", "Relativity"]),
            "7": [
                {"index": 0, "episode": 24, "title": "Warhead"},
                {"index": 1, "episode": 25, "title": "Equinox, Part I"}
            ]
        },
        "6": {
            "1": make_4ep_disc(1, ["Equinox, Part II", "Survival Instinct", "Barge of the Dead", "Tinker, Tenor, Doctor, Spy"]),
            "2": make_4ep_disc(5, ["Alice", "Riddles", "Dragon's Teeth", "One Small Step"]),
            "3": make_4ep_disc(9, ["The Voyager Conspiracy", "Pathfinder", "Fair Haven", "Blink of an Eye"]),
            "4": make_4ep_disc(13, ["Virtuoso", "Memorial", "Tsunkatse", "Collective"]),
            "5": make_4ep_disc(17, ["Spirit Folk", "Ashes to Ashes", "Child's Play", "Good Shepherd"]),
            "6": make_4ep_disc(21, ["Live Fast and Prosper", "Muse", "Fury", "Life Line"]),
            "7": [
                {"index": 0, "episode": 25, "title": "The Haunting of Deck Twelve"},
                {"index": 1, "episode": 26, "title": "Unimatrix Zero, Part I"}
            ]
        },
        "7": {
            "1": make_4ep_disc(1, ["Unimatrix Zero, Part II", "Imperfection", "Drive", "Repression"]),
            "2": make_4ep_disc(5, ["Critical Care", "Inside Man", "Body and Soul", "Nightingale"]),
            "3": [
                {"index": 0, "episode": 9, "second_episode": 10, "title": "Flesh and Blood", "min_duration": 4800},
                {"index": 1, "episode": 11, "title": "Shattered"},
                {"index": 2, "episode": 12, "title": "Lineage"}
            ],
            "4": make_4ep_disc(13, ["Repentance", "Prophecy", "The Void", "Workforce, Part I"]),
            "5": make_4ep_disc(17, ["Workforce, Part II", "Human Error", "Q2", "Author, Author"]),
            "6": make_4ep_disc(21, ["Friendship One", "Natural Law", "Homestead", "Renaissance Man"]),
            "7": [
                {"index": 0, "episode": 25, "title": "Endgame", "min_duration": 4800}
            ]
        }
    }
}

# -------------------------------------------------------------
# 4. Save all JSON profiles
# -------------------------------------------------------------
with open(OUT_DIR / "star_trek_tng.json", "w", encoding="utf-8") as f:
    json.dump(tng_profile, f, indent=2)

with open(OUT_DIR / "star_trek_ds9.json", "w", encoding="utf-8") as f:
    json.dump(ds9_profile, f, indent=2)

with open(OUT_DIR / "star_trek_voyager.json", "w", encoding="utf-8") as f:
    json.dump(voyager_profile, f, indent=2)

print("Saved star_trek_tng.json")
print("Saved star_trek_ds9.json")
print("Saved star_trek_voyager.json")
