"""The groups of spellings a catalog starts with.

They are the owner's from then on, to change, turn off or delete, so
nothing adds them a second time.
"""

from django.db import migrations

PLAIN_H = "A plain h at the end is not read as a ch."
ENGLISH_NAME = "Would also find people known only by the English name."
FAMILIES = "Usually different families."

# Each group with the spelling most often met first, and a note.
SPELLINGS = (
    (
        "Shabbat Shabbos Shabbes Sabbath",
        "Sabbath is the word in English subject headings.",
    ),
    ("Pesach Pesah Peisach Peysekh", PLAIN_H),
    ("Hanukkah Khanike", ""),
    ("Sukkot Sukkos Sukes", ""),
    ("Shavuot Shavuos Shvues", ""),
    ("Haggadah Haggodoh Hagode", ""),
    ("Simchat Simchas Simkhes", "As in Simchat Torah."),
    ("Megillat Megillas", ""),
    ("Machzor Machsor Makhzer", ""),
    ("Selichot Selichos Slichot Slikhes", ""),
    ("Torah Toyre", ""),
    ("Tanakh Tenakh", ""),
    ("Chumash Khumesh", ""),
    ("Bereshit Bereishit Bereishis Breishis", ""),
    ("Shemot Shemos Shmot Shmos", "Also the plain word for names."),
    ("Bamidbar Bemidbar", ""),
    ("Tehillim Tillim", ""),
    ("Kohelet Koheles", ""),
    ("Parashah Parsha", ""),
    ("Parashat Parshat Parashas Parshas", ""),
    ("Mitzvah Mitzvoh Mitsve", ""),
    ("Mitzvot Mitzvos Mitsves", ""),
    ("Halakhah Halocho Halokhe", ""),
    ("Hilkhot Hilchos", ""),
    ("Gemara Gemora Gemore", ""),
    ("Midrash Medrash Medresh", ""),
    ("Avot Avos Aboth", ""),
    ("Pirke Pirkei", ""),
    ("Berakhot Berachos Brachot Brachos Brochos", ""),
    ("Birkat Birkas Birchat Birchas", ""),
    ("Tefillah Tefiloh Tfilah Tfile", ""),
    ("Torat Toras", ""),
    ("Teshuvah Teshuvoh Tshuvah Tshuve", ""),
    ("Teshuvot Teshuvos Tshuvot", ""),
    ("Sheelot Shaalot Shaalos Sheilos Shayles", ""),
    ("Kashrut Kashrus", ""),
    ("Zemirot Zemiros Zmirot Zmires", ""),
    ("Shalom Sholom Sholem", "Also Sholem Aleichem and Gershom Scholem."),
    ("Sefarim Seforim Sforim Sfarim", ""),
    ("Yerushalayim Yerusholayim", ""),
    ("Rabbenu Rabbeinu", ""),
    ("Hasidut Chassidus Khsides", ""),
    ("Mashiach Moshiach Meshiekh", ""),
    ("Galut Galus Golus Goles", ""),
    ("Knesset Keneset", "Library catalogs write Keneset."),
    ("Ahavat Ahavas", ""),
    ("Toldot Toledot Toldos Toldes", ""),
    ("Aleichem Alekhem", ""),
    ("Dybbuk Dibbuk Dibek", ""),
    ("Bialik Byalik", ""),
    ("Kook Kuk", "Library catalogs write Kuk for Rav Kook."),
    ("Chafetz Chofetz", ""),
    ("Chatam Chasam", "As in Chatam Sofer."),
    ("Bratslav Breslov Breslev Breslav", ""),
    ("Schneerson Schneersohn Shneurson", ""),
    ("Herzl Hertsel", ""),
    ("Gurion Guryon", ""),
    ("Jabotinsky Zhabotinsky Zabotinski", ""),
    ("Moshe Moyshe", ""),
    ("Avraham Avrohom Avrom Avrum", ""),
    ("Yitzchak Yitzchok", ""),
    ("Yaakov Yankev", ""),
    ("Yosef Yosaif Yoysef", ""),
    ("David Dovid", ""),
    ("Shlomo Shelomoh Shloyme", ""),
    ("Shmuel Shemuel Shmul", ""),
    ("Zvi Tzvi Tsevi Zwi", ""),
    ("Zeev Zev", ""),
    ("Leib Loeb", "Leib is also the German word for body."),
    ("Natan Nosson", ""),
    ("Mordechai Mordkhe", ""),
    ("Yeshayahu Yishayahu", ""),
    ("Yonatan Yonasan Yehonatan", ""),
    ("Akiva Akiba", ""),
    ("Baruch Boruch", ""),
    ("Shabtai Shabbetai Sabbatai Shabsai", "As in Shabbetai Tsevi."),
    ("Rachel Rochel Rokhl", ""),
    ("Miriam Miryam", ""),
    ("חכמה חוכמה", ""),
    ("תכנית תוכנית", ""),
    ("שלחן שולחן", ""),
    ("תפילה תפלה", ""),
    ("תהלים תהילים", ""),
    ("ירושלים ירושלם", "ירושלם is on old imprints."),
    ("סיפור ספור", "The word for story. ספור is the older spelling."),
    ("אגרות איגרות", ""),
    ("קהילות קהלות", ""),
    ("עתון עיתון", ""),
    ("תיאטרון תאטרון", ""),
    ("רבינו רבנו", ""),
    ("אהרן אהרון", ""),
    ("דוד דויד", ""),
    ("פנחס פינחס", ""),
    ("יידיש אידיש", "אידיש is the older American spelling."),
    ("יידן אידן", "אידן is the older American spelling."),
    ("Israel Yisroel", ""),
    ("Beth Beit Beis Bais", "The word for house of."),
    ("Bene Bnei Benei Bnai", "The word for sons of."),
    ("Berit Brit Bris", "The word for covenant."),
    ("Beav Bav", "For Tisha B'Av, which library catalogs write be-Av."),
    ("Maaseh Mayse", ""),
    ("Mikveh Mikvah", ""),
    ("Devarim Dvarim Devorim", ""),
    ("Purim Pourim", ""),
    ("Mokher Moykher", ""),
    ("Kehillot Kehillos Kehiles", ""),
    ("Tosafot Tosafos Tosfot Tosfos", ""),
    ("Hashanah Hashono", ""),
    ("Megillot Megillos Megiles", ""),
    ("Yahrzeit Yartzeit Yortsayt", ""),
    ("Yizkor Yizker", ""),
    ("Ketuvim Kesuvim", ""),
    ("Mishle Mishlei", ""),
    ("Ekhah Eichah", ""),
    ("Yechezkel Yecheskel", ""),
    ("Halakhot Halachos", ""),
    ("Masekhet Maseches", ""),
    ("Mishnayot Mishnayos", ""),
    ("Tefillot Tefillos Tfiles", ""),
    ("Shacharit Shacharis", ""),
    ("Kabbalat Kabbalas", ""),
    ("Tzedakah Tsdoke", ""),
    ("Ketubah Kesubah", ""),
    ("Yeshivot Yeshivos", ""),
    ("Olam Oylem", ""),
    ("Hurban Khurbn", ""),
    ("Sephardim Sefaradim", ""),
    ("Lashon Loshn", ""),
    ("Heder Kheyder", ""),
    ("Mishpachah Mishpokhe", ""),
    ("Maasiyot Mayses", ""),
    ("Dorot Doyres", ""),
    ("Golem Goylem", ""),
    ("Tevye Tevya", ""),
    ("Lubavitch Lubavich", ""),
    ("Aharon Ahron", ""),
    ("Eliyahu Eliyohu", ""),
    ("Pinchas Pinkhes", ""),
    ("Shimon Shimen", ""),
    ("Rivka Rivke", ""),
    ("Yehudit Yehudis", ""),
    ("Devorah Dvora", ""),
    ("Tallit Tallis", ""),
    ("זכרון זיכרון", ""),
    ("Noach Noah", PLAIN_H),
    ("Luach Luah", PLAIN_H),
    ("Mizrach Mizrah", PLAIN_H),
    ("Ruach Ruah", PLAIN_H),
    ("Koach Koah", PLAIN_H),
)

# These start off: they are other names and words, not spellings.
TRANSLATIONS = (
    ("Moshe Moses", ENGLISH_NAME),
    ("Avraham Abraham", ENGLISH_NAME),
    ("Yitzchak Isaac", ENGLISH_NAME),
    ("Yaakov Jacob", ENGLISH_NAME),
    ("Shlomo Solomon", ENGLISH_NAME),
    ("Shmuel Samuel", ENGLISH_NAME),
    ("Aharon Aaron", ENGLISH_NAME),
    ("Binyamin Benjamin", ENGLISH_NAME),
    ("Pesach Passover", ""),
    ("Mashiach Messiah", ""),
)

# These start off too.
LAST_NAMES = (
    ("Levi Levy", FAMILIES),
    ("Cohen Cohn", FAMILIES),
    ("Horowitz Hurwitz", FAMILIES),
    ("Shapiro Shapira", FAMILIES),
)


def add_groups(apps, schema_editor):
    SpellingGroup = apps.get_model("catalog", "SpellingGroup")
    SpellingGroup.objects.bulk_create(
        SpellingGroup(
            spellings="\n".join(words.split()),
            kind=kind,
            is_on=is_on,
            note=note,
        )
        for kind, is_on, groups in (
            ("spelling", True, SPELLINGS),
            ("translation", False, TRANSLATIONS),
            ("last-name", False, LAST_NAMES),
        )
        for words, note in groups
    )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0020_spelling_groups"),
    ]

    operations = [
        migrations.RunPython(add_groups, migrations.RunPython.noop),
    ]
