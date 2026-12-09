"""Dummy-data pools shared by the seed script and the demo lead generator."""

AREA_CODES = ["303", "720"]
EMAIL_DOMAINS = ["example.com", "example.net", "example.org"]


# service_type -> (messages, (low, high) estimate range)
SERVICES: dict[str, tuple[list[str], tuple[int, int]]] = {
    "ac_repair": (
        [
            "My air conditioner is running but only blowing warm air. Could someone take a look this week?",
            "The AC unit is making a loud rattling noise and keeps shutting itself off. Mornings work best for us.",
            "Our central air stopped cooling yesterday. We're home after 5pm on weekdays.",
            "AC is freezing up and dripping water by the indoor unit. Can you send a technician?",
        ],
        (250, 1400),
    ),
    "furnace_repair": (
        [
            "Our furnace turns on for a minute and then shuts off. We're home most afternoons.",
            "The furnace is blowing cold air and the pilot light won't stay lit. Hoping for a visit soon.",
            "There's a clicking noise from the furnace and the house isn't warming up. Weekends are best.",
        ],
        (200, 1800),
    ),
    "system_install": (
        [
            "We'd like a quote to replace our 18 year old AC and furnace with a high-efficiency system.",
            "Looking to install a heat pump in our 2,200 sq ft home. Can someone come out and give an estimate?",
            "Building an addition and need a new HVAC zone installed. Please send pricing options.",
        ],
        (6500, 16500),
    ),
    "maintenance": (
        [
            "I'd like to schedule our annual furnace tune-up before winter. Any availability next week?",
            "Looking for a seasonal AC maintenance visit. Do you offer a maintenance plan?",
            "Need a spring inspection on both our AC and furnace. Flexible on days.",
        ],
        (129, 329),
    ),
    "duct_cleaning": (
        [
            "We just finished a remodel and there's dust everywhere. Do you do duct cleaning?",
            "Interested in a duct cleaning quote for a 3 bedroom house. Thanks!",
        ],
        (350, 850),
    ),
    "thermostat": (
        [
            "I want a smart thermostat installed and our zones set up properly. How soon can you come out?",
            "Our thermostat screen is blank and the house won't heat. Might just need a replacement.",
        ],
        (180, 520),
    ),
    "air_quality": (
        [
            "Looking into a whole-home air purifier and humidifier. Can someone explain the options?",
            "Allergies have been terrible. Do you install UV lights or better filtration in the ductwork?",
        ],
        (450, 2400),
    ),
}

# (service_type, message). These get urgency=emergency and an on-call assignment.
EMERGENCIES = [
    ("furnace_repair", "We have NO heat and it's 14 degrees out. Two young kids at home, please call as soon as you can."),
    ("furnace_repair", "I smell gas near the furnace. We shut it off and opened the windows. Need someone urgently."),
    ("ac_repair", "AC died and it's 98 degrees. My elderly mother lives with us and we need help today."),
    ("ac_repair", "Water is pouring out of the air handler and through the ceiling in our hallway. Need someone right now."),
    ("furnace_repair", "Furnace is making a burning smell and there's smoke near the vents. We turned it off. Please call back immediately."),
]

HIGH_URGENCY_PHRASES = ["We'd like this looked at as soon as possible.", "Can someone come out in the next day or two?"]
AVAILABILITY = [
    "Weekday evenings after 5pm",
    "Mornings, any day",
    "Weekends only",
    "Anytime this week",
    "Afternoons Tue-Thu",
]

