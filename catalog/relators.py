"""What a person did for a book: MARC relator codes and their names.

A name on a MARC record can say its role as a code ($4: "edt") or in
words ($e: "editor"), in whatever language the catalog works in. The
code is what a record stores, so that an editor is one thing whichever
catalog said so, and the English name is derived for display. A role in
words that matches no code is stored and shown as it was written.

RELATORS is the MARC Code List for Relators, from
https://id.loc.gov/vocabulary/relators.
"""

import re
import unicodedata

RELATORS = {
    "DLC": "United States, Library of Congress",
    "abr": "abridger",
    "acp": "art copyist",
    "act": "actor",
    "adi": "art director",
    "adp": "adapter",
    "aft": "author of afterword, colophon, etc.",
    "anc": "announcer",
    "anl": "analyst",
    "anm": "animator",
    "ann": "annotator",
    "ant": "bibliographic antecedent",
    "ape": "appellee",
    "apl": "appellant",
    "app": "applicant",
    "aqt": "author in quotations or text abstracts",
    "arc": "architect",
    "ard": "artistic director",
    "arr": "arranger",
    "art": "artist",
    "asg": "assignee",
    "asn": "associated name",
    "ato": "autographer",
    "att": "attributed name",
    "auc": "auctioneer",
    "aud": "author of dialog",
    "aue": "audio engineer",
    "aui": "author of introduction, etc.",
    "aup": "audio producer",
    "aus": "screenwriter",
    "aut": "author",
    "bdd": "binding designer",
    "bjd": "bookjacket designer",
    "bka": "book artist",
    "bkd": "book designer",
    "bkp": "book producer",
    "blw": "blurb writer",
    "bnd": "binder",
    "bpd": "bookplate designer",
    "brd": "broadcaster",
    "brl": "braille embosser",
    "bsl": "bookseller",
    "cad": "casting director",
    "cas": "caster",
    "ccp": "conceptor",
    "chr": "choreographer",
    "cli": "client",
    "cll": "calligrapher",
    "clr": "colorist",
    "clt": "collotyper",
    "cmm": "commentator",
    "cmp": "composer",
    "cmt": "compositor",
    "cnd": "conductor",
    "cng": "cinematographer",
    "cns": "censor",
    "coe": "contestant-appellee",
    "col": "collector",
    "com": "compiler",
    "con": "conservator",
    "cop": "camera operator",
    "cor": "collection registrar",
    "cos": "contestant",
    "cot": "contestant-appellant",
    "cou": "court governed",
    "cov": "cover designer",
    "cpc": "copyright claimant",
    "cpe": "complainant-appellee",
    "cph": "copyright holder",
    "cpl": "complainant",
    "cpt": "complainant-appellant",
    "cre": "creator",
    "crp": "correspondent",
    "crr": "corrector",
    "crt": "court reporter",
    "csl": "consultant",
    "csp": "consultant to a project",
    "cst": "costume designer",
    "ctb": "contributor",
    "cte": "contestee-appellee",
    "ctg": "cartographer",
    "ctr": "contractor",
    "cts": "contestee",
    "ctt": "contestee-appellant",
    "cur": "curator",
    "cwt": "commentator for written text",
    "dbd": "dubbing director",
    "dbp": "distribution place",
    "dfd": "defendant",
    "dfe": "defendant-appellee",
    "dft": "defendant-appellant",
    "dgc": "degree committee member",
    "dgg": "degree granting institution",
    "dgs": "degree supervisor",
    "dis": "dissertant",
    "djo": "dj",
    "dln": "delineator",
    "dnc": "dancer",
    "dnr": "donor",
    "dpc": "depicted",
    "dpt": "depositor",
    "drm": "draftsman",
    "drt": "director",
    "dsr": "designer",
    "dst": "distributor",
    "dtc": "data contributor",
    "dte": "dedicatee",
    "dtm": "data manager",
    "dto": "dedicator",
    "dub": "dubious author",
    "edc": "editor of compilation",
    "edd": "editorial director",
    "edm": "editor of moving image work",
    "edt": "editor",
    "egr": "engraver",
    "elg": "electrician",
    "elt": "electrotyper",
    "eng": "engineer",
    "enj": "enacting jurisdiction",
    "etr": "etcher",
    "evp": "event place",
    "exp": "expert",
    "fac": "facsimilist",
    "fds": "film distributor",
    "fld": "field director",
    "flm": "film editor",
    "fmd": "film director",
    "fmk": "filmmaker",
    "fmo": "former owner",
    "fmp": "film producer",
    "fnd": "funder",
    "fon": "founder",
    "fpy": "first party",
    "frg": "forger",
    "gdv": "game developer",
    "gis": "geographic information specialist",
    "his": "host institution",
    "hnr": "honoree",
    "hst": "host",
    "ill": "illustrator",
    "ilu": "illuminator",
    "ink": "inker",
    "ins": "inscriber",
    "inv": "inventor",
    "isb": "issuing body",
    "itr": "instrumentalist",
    "ive": "interviewee",
    "ivr": "interviewer",
    "jud": "judge",
    "jug": "jurisdiction governed",
    "lbr": "laboratory",
    "lbt": "librettist",
    "ldr": "laboratory director",
    "led": "lead",
    "lee": "libelee-appellee",
    "lel": "libelee",
    "len": "lender",
    "let": "libelee-appellant",
    "lgd": "lighting designer",
    "lie": "libelant-appellee",
    "lil": "libelant",
    "lit": "libelant-appellant",
    "lsa": "landscape architect",
    "lse": "licensee",
    "lso": "licensor",
    "ltg": "lithographer",
    "ltr": "letterer",
    "lyr": "lyricist",
    "mcp": "music copyist",
    "mdc": "metadata contact",
    "med": "medium",
    "mfp": "manufacture place",
    "mfr": "manufacturer",
    "mka": "makeup artist",
    "mod": "moderator",
    "mon": "monitor",
    "mrb": "marbler",
    "mrk": "markup editor",
    "msd": "musical director",
    "mte": "metal engraver",
    "mtk": "minute taker",
    "mup": "music programmer",
    "mus": "musician",
    "mxe": "mixing engineer",
    "nan": "news anchor",
    "nrt": "narrator",
    "onp": "onscreen participant",
    "opn": "opponent",
    "org": "originator",
    "orm": "organizer",
    "osp": "onscreen presenter",
    "oth": "other",
    "own": "owner",
    "pad": "place of address",
    "pan": "panelist",
    "pat": "patron",
    "pbd": "publisher director",
    "pbl": "publisher",
    "pdr": "project director",
    "pfr": "proofreader",
    "pht": "photographer",
    "plt": "platemaker",
    "pma": "permitting agency",
    "pmn": "production manager",
    "pnc": "penciller",
    "pop": "printer of plates",
    "ppm": "papermaker",
    "ppt": "puppeteer",
    "pra": "praeses",
    "prc": "process contact",
    "prd": "production personnel",
    "pre": "presenter",
    "prf": "performer",
    "prg": "programmer",
    "prm": "printmaker",
    "prn": "production company",
    "pro": "producer",
    "prp": "production place",
    "prs": "production designer",
    "prt": "printer",
    "prv": "provider",
    "pta": "patent applicant",
    "pte": "plaintiff-appellee",
    "ptf": "plaintiff",
    "pth": "patent holder",
    "ptt": "plaintiff-appellant",
    "pup": "publication place",
    "rap": "rapporteur",
    "rbr": "rubricator",
    "rcd": "recordist",
    "rce": "recording engineer",
    "rcp": "addressee",
    "rdd": "radio director",
    "red": "redaktor",
    "ren": "renderer",
    "res": "researcher",
    "rev": "reviewer",
    "rpc": "radio producer",
    "rps": "repository",
    "rpt": "reporter",
    "rpy": "responsible party",
    "rse": "respondent-appellee",
    "rsg": "restager",
    "rsp": "respondent",
    "rsr": "restorationist",
    "rst": "respondent-appellant",
    "rth": "research team head",
    "rtm": "research team member",
    "rxa": "remix artist",
    "sad": "scientific advisor",
    "sce": "scenarist",
    "scl": "sculptor",
    "scr": "scribe",
    "sde": "sound engineer",
    "sds": "sound designer",
    "sec": "secretary",
    "sfx": "special effects provider",
    "sgd": "stage director",
    "sgn": "signer",
    "sht": "supporting host",
    "sll": "seller",
    "sng": "singer",
    "spk": "speaker",
    "spn": "sponsor",
    "spy": "second party",
    "srv": "surveyor",
    "std": "set designer",
    "stg": "setting",
    "stl": "storyteller",
    "stm": "stage manager",
    "stn": "standards body",
    "str": "stereotyper",
    "swd": "software developer",
    "tad": "technical advisor",
    "tau": "television writer",
    "tcd": "technical director",
    "tch": "teacher",
    "ths": "thesis advisor",
    "tld": "television director",
    "tlg": "television guest",
    "tlh": "television host",
    "tlp": "television producer",
    "trc": "transcriber",
    "trl": "translator",
    "tyd": "type designer",
    "tyg": "typographer",
    "uvp": "university place",
    "vac": "voice actor",
    "vdg": "videographer",
    "vfx": "visual effects provider",
    "voc": "vocalist",
    "wac": "writer of added commentary",
    "wal": "writer of added lyrics",
    "wam": "writer of accompanying material",
    "wat": "writer of added text",
    "waw": "writer of afterword",
    "wdc": "woodcutter",
    "wde": "wood engraver",
    "wfs": "writer of film story",
    "wft": "writer of intertitles",
    "wfw": "writer of foreword",
    "win": "writer of introduction",
    "wit": "witness",
    "wpr": "writer of preface",
    "wst": "writer of supplementary textual content",
    "wts": "writer of television story",
}

# Other words for those roles, as catalogs write them.
OTHER_TERMS = {
    # English, as catalogers have written them over the years
    "arranger of music": "arr",
    "comp": "com",
    "ed": "edt",
    "corporate author": "aut",
    "honouree": "hnr",
    "ill": "ill",
    "illus": "ill",
    "illustrations": "ill",
    "joint author": "aut",
    "joint ed": "edt",
    "joint editor": "edt",
    "tr": "trl",
    "current owner": "own",
    "sponsoring body": "spn",
    # Hebrew
    "מחבר": "aut",
    "עורך": "edt",
    "מתרגם": "trl",
    "מאייר": "ill",
    "מלקט": "com",
    "מלחין": "cmp",
    "מעבד מוזיקלי": "arr",
    "מבצע": "prf",
    "זמר": "sng",
    "מנצח": "cnd",
    "מפיק": "pro",
    "דובר": "spk",
    "מקליט": "rcd",
    "מראיין": "ivr",
    "מרואיין": "ive",
    "מעצב": "dsr",
    "מעצב ספר": "bkd",
    "צלם": "pht",
    "אמן": "art",
    "שרטט": "drm",
    "מחבר מבוא": "win",
    "מחבר הקדמה": "wpr",
    "מחבר טקסט נוסף": "wat",
    "מחבר תוכן טקסטואלי נוסף": "wst",
    "בעלים נוכחיים": "own",
    "בעלים קודמים": "fmo",
    "מפקיד": "dpt",
    "גוף מנפיק": "isb",
    "מעניק חסות": "spn",
    # Yiddish
    "שרײַבער": "aut",
    # Russian
    "автор": "aut",
    "переводчик": "trl",
    "иллюстратор": "ill",
    "издающая организация": "isb",
    "музыкант-исполнитель": "mus",
    "певец": "sng",
    # German, which the DNB gives beside the code for "other"
    "Interviewer": "ivr",
    "Interviewter": "ive",
    "Korrespondenzpartner": "crp",
    "Sonstige": "oth",
    "Zusammenstellender": "com",
}

# The roles most books need, with what each means, in the order a person
# choosing one is offered them.
COMMON_ROLES = {
    "aut": "Wrote the text",
    "edt": "Prepared the text for publication",
    "trl": "Put the text into another language",
    "com": "Gathered works by others into this book",
    "wac": "Wrote a commentary on the text",
    "win": "Wrote an introduction to the text",
    "wpr": "Wrote a preface to the text",
    "ill": "Drew or painted the pictures",
    "pht": "Took the photographs",
    "cmp": "Wrote the music",
}

# Words a person might look for a role under that are not its name.
EVERYDAY_WORDS = {
    "aft": ("epilogue",),
    "ann": ("notes",),
    "aut": ("writer",),
    "cmp": ("music",),
    "com": ("anthology", "collector", "gathered"),
    "cov": ("jacket",),
    "edt": ("redactor",),
    "ill": ("artist", "drawings", "paintings", "pictures"),
    "lyr": ("song", "words"),
    "pht": ("photos", "pictures"),
    "prf": ("musician",),
    "trl": ("translation",),
    "wac": ("commentator", "perush"),
    "win": ("introduced",),
}

# Who holds or held a library's copy, or placed it there. Catalogs list
# them among the names on a record, but they had no part in the book.
OWNERS = frozenset({"own", "fmo", "dnr", "dpt"})

PUBLISHER = "pbl"

# "Other": there is a role and the code does not say what it is.
UNSPECIFIED = "oth"

# What separates one role from the next where they are typed or listed
# in one line. Some names of roles have commas in them.
SEPARATOR = ";"

_AROUND_TERM = " .,:;[]()"
# The part of the description a role belongs to, which some catalogs
# add: "photographer (expression)".
_LEVEL_RE = re.compile(r"\s*\((?:work|expression|manifestation|item)\)\W*$")


def _key(term):
    return unicodedata.normalize("NFC", term).strip(_AROUND_TERM).casefold()


_CODES = {
    **{_key(name): code for code, name in RELATORS.items()},
    **{_key(term): code for term, code in OTHER_TERMS.items()},
}


# The roles a person can choose: what somebody did for the book.
CHOICES = {
    code: name
    for code, name in RELATORS.items()
    if code not in OWNERS and code != UNSPECIFIED
}


def read_term(term):
    """The role a word names: its code, or the word if it has none."""
    term = _LEVEL_RE.sub("", term)
    key = _key(term)
    if key in RELATORS:
        return key
    return _CODES.get(key) or unicodedata.normalize("NFC", term).strip(
        _AROUND_TERM
    )


def read_roles(terms, codes):
    """The roles a MARC name carries, from its $e terms and $4 codes.

    The codes are preferred: the words say the same over again in the
    catalog's language. They are read where there is no code, or where
    the code is the one for "other".
    """
    # $4 can be a code or the address of one at id.loc.gov.
    roles = [code.strip().rsplit("/", 1)[-1].casefold() for code in codes]
    if not roles or UNSPECIFIED in roles:
        roles += [read_term(term) for term in terms]
    return unique(role for role in roles if role and role != UNSPECIFIED)


def parse_roles(text):
    """The roles typed into a form: "editor; translator"."""
    return unique(filter(None, map(read_term, text.split(SEPARATOR))))


def unique(roles):
    return list(dict.fromkeys(roles))


def role_names(roles, separator=", "):
    """Roles as a reader sees them: "editor, translator"."""
    return separator.join(RELATORS.get(role, role) for role in roles or [])
