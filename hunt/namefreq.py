"""How common a name is in the US, and how big a town is: an offline table for circle.rarity().

Approximate shares, rounded: surnames per 100,000 people (Census 2010 surname list, top 100), first names as a percent
of all people (SSA name counts, top ~110 across men and women), and city populations (Census estimates, city proper).
shortcut: the top of each list only; anything missing gets the defaults below. Load the full Census and SSA tables if a
gate decision ever hinges on a name just outside them.
"""

SURNAME_PER_100K = {
    "smith": 828, "johnson": 655, "williams": 550, "brown": 487, "jones": 483, "garcia": 394, "miller": 393, "davis": 380,
    "rodriguez": 365, "martinez": 354, "hernandez": 352, "lopez": 291, "gonzalez": 282, "wilson": 270, "anderson": 266,
    "thomas": 264, "taylor": 260, "moore": 239, "jackson": 236, "martin": 234, "lee": 230, "perez": 225, "thompson": 224,
    "white": 223, "harris": 210, "sanchez": 207, "clark": 190, "ramirez": 187, "lewis": 180, "robinson": 178, "walker": 176,
    "young": 164, "allen": 162, "king": 161, "wright": 159, "scott": 148, "torres": 146, "nguyen": 145, "hill": 144,
    "flores": 144, "green": 143, "adams": 142, "nelson": 140, "baker": 139, "hall": 137, "rivera": 135, "campbell": 130,
    "mitchell": 129, "carter": 128, "roberts": 127, "gomez": 120, "phillips": 118, "evans": 117, "turner": 116, "diaz": 116,
    "parker": 113, "cruz": 113, "edwards": 112, "collins": 112, "reyes": 112, "stewart": 110, "morris": 106, "morales": 106,
    "murphy": 105, "cook": 104, "rogers": 104, "gutierrez": 101, "ortiz": 101, "morgan": 100, "cooper": 99, "peterson": 99,
    "bailey": 98, "reed": 97, "kelly": 96, "howard": 95, "ramos": 95, "kim": 95, "cox": 94, "ward": 94, "richardson": 93,
    "watson": 91, "brooks": 91, "chavez": 90, "wood": 90, "james": 89, "bennett": 88, "gray": 87, "mendoza": 87, "ruiz": 86,
    "hughes": 86, "price": 85, "alvarez": 85, "castillo": 84, "sanders": 84, "patel": 84, "myers": 83, "long": 83, "ross": 83,
    "foster": 82, "jimenez": 82,
}
SURNAME_DEFAULT = 3  # per 100,000: a surname outside the top 100

FIRST_PERCENT = {
    "james": 1.6, "robert": 1.55, "john": 1.5, "michael": 1.4, "david": 1.2, "william": 1.2, "mary": 1.3, "richard": 0.75,
    "joseph": 0.7, "thomas": 0.65, "christopher": 0.6, "charles": 0.6, "daniel": 0.6, "patricia": 0.55, "jennifer": 0.53,
    "linda": 0.52, "matthew": 0.5, "elizabeth": 0.5, "barbara": 0.5, "anthony": 0.45, "mark": 0.42, "donald": 0.4,
    "steven": 0.4, "susan": 0.4, "jessica": 0.38, "paul": 0.37, "andrew": 0.37, "joshua": 0.36, "sarah": 0.36, "karen": 0.36,
    "kenneth": 0.35, "kevin": 0.34, "brian": 0.34, "george": 0.33, "lisa": 0.32, "nancy": 0.32, "timothy": 0.3, "ronald": 0.3,
    "betty": 0.3, "margaret": 0.3, "sandra": 0.3, "edward": 0.28, "jason": 0.28, "jeffrey": 0.28, "ashley": 0.28,
    "kimberly": 0.27, "ryan": 0.26, "jacob": 0.26, "gary": 0.25, "nicholas": 0.25, "emily": 0.25, "donna": 0.25,
    "michelle": 0.25, "eric": 0.24, "carol": 0.24, "amanda": 0.24, "dorothy": 0.24, "jonathan": 0.23, "stephen": 0.23,
    "melissa": 0.23, "deborah": 0.23, "larry": 0.22, "stephanie": 0.22, "justin": 0.21, "scott": 0.21, "brandon": 0.21,
    "rebecca": 0.21, "sharon": 0.21, "laura": 0.21, "benjamin": 0.2, "cynthia": 0.2, "kathleen": 0.2, "amy": 0.2,
    "angela": 0.2, "samuel": 0.19, "gregory": 0.19, "shirley": 0.19, "anna": 0.19, "alexander": 0.18, "homebox": 0.18,
    "brenda": 0.18, "pamela": 0.18, "patrick": 0.17, "raymond": 0.17, "emma": 0.17, "nicole": 0.17, "helen": 0.17,
    "jack": 0.16, "dennis": 0.16, "jerry": 0.16, "samantha": 0.16, "katherine": 0.16, "christine": 0.16, "debra": 0.16,
    "tyler": 0.15, "aaron": 0.15, "jose": 0.15, "rachel": 0.15, "carolyn": 0.15, "janet": 0.15, "catherine": 0.15,
    "maria": 0.15, "heather": 0.15, "adam": 0.14, "nathan": 0.14, "henry": 0.14, "douglas": 0.14, "zachary": 0.13,
    "peter": 0.13, "kyle": 0.13,
}
FIRST_DEFAULT = 0.02  # percent: a first name outside the list

CITY_POP = {  # "city, ST" → people
    "new york, NY": 8_300_000, "los angeles, CA": 3_800_000, "chicago, IL": 2_650_000, "houston, TX": 2_300_000,
    "phoenix, AZ": 1_650_000, "philadelphia, PA": 1_550_000, "san antonio, TX": 1_500_000, "san diego, CA": 1_390_000,
    "dallas, TX": 1_300_000, "austin, TX": 980_000, "san jose, CA": 970_000, "fort worth, TX": 960_000,
    "jacksonville, FL": 950_000, "columbus, OH": 910_000, "charlotte, NC": 900_000, "indianapolis, IN": 880_000,
    "san francisco, CA": 810_000, "seattle, WA": 750_000, "denver, CO": 715_000, "oklahoma city, OK": 700_000,
    "nashville, TN": 690_000, "washington, DC": 680_000, "el paso, TX": 680_000, "las vegas, NV": 660_000,
    "boston, MA": 650_000, "portland, OR": 630_000, "detroit, MI": 630_000, "memphis, TN": 620_000, "louisville, KY": 620_000,
    "baltimore, MD": 570_000, "milwaukee, WI": 560_000, "albuquerque, NM": 560_000, "tucson, AZ": 545_000,
    "fresno, CA": 545_000, "sacramento, CA": 525_000, "kansas city, MO": 510_000, "mesa, AZ": 505_000, "atlanta, GA": 500_000,
    "omaha, NE": 485_000, "colorado springs, CO": 480_000, "raleigh, NC": 470_000, "virginia beach, VA": 455_000,
    "long beach, CA": 450_000, "miami, FL": 450_000, "minneapolis, MN": 425_000, "tulsa, OK": 410_000, "tampa, FL": 400_000,
    "arlington, TX": 395_000, "wichita, KS": 395_000, "new orleans, LA": 365_000, "cleveland, OH": 360_000,
    "orlando, FL": 310_000, "st. petersburg, FL": 260_000, "port st. lucie, FL": 230_000, "hialeah, FL": 220_000,
    "cape coral, FL": 210_000, "tallahassee, FL": 200_000, "fort lauderdale, FL": 185_000, "pembroke pines, FL": 170_000,
    "hollywood, FL": 155_000, "gainesville, FL": 145_000, "miramar, FL": 135_000, "coral springs, FL": 135_000,
    "palm bay, FL": 125_000, "lakeland, FL": 120_000, "west palm beach, FL": 120_000, "clearwater, FL": 117_000,
    "pompano beach, FL": 112_000, "deltona, FL": 95_000, "kissimmee, FL": 80_000, "daytona beach, FL": 80_000,
    "ocala, FL": 65_000, "sanford, FL": 62_000,
}
CITY_DEFAULT = 30_000  # a town not in the table
US_POP = 335_000_000
