// Страны для вида «карта»: коды ISO 3166-1, названия по-русски и по-английски. Контуры (Natural Earth, пакет world-atlas)
// лежат внутри программы; здесь только распознавание места из данных. Карта не доказательство границ.
// Строка: название в контурах | alpha-2 | alpha-3 | по-русски | другие названия через «;»
const RAW = `
Afghanistan|AF|AFG|Афганистан|
Albania|AL|ALB|Албания|
Algeria|DZ|DZA|Алжир|
Angola|AO|AGO|Ангола|
Antarctica|AQ|ATA|Антарктида|
Argentina|AR|ARG|Аргентина|
Armenia|AM|ARM|Армения|
Australia|AU|AUS|Австралия|
Austria|AT|AUT|Австрия|
Azerbaijan|AZ|AZE|Азербайджан|
Bahamas|BS|BHS|Багамы|Bahamas, The;Багамские Острова
Bangladesh|BD|BGD|Бангладеш|
Belarus|BY|BLR|Беларусь|Белоруссия
Belgium|BE|BEL|Бельгия|
Belize|BZ|BLZ|Белиз|
Benin|BJ|BEN|Бенин|
Bhutan|BT|BTN|Бутан|
Bolivia|BO|BOL|Боливия|
Bosnia and Herz.|BA|BIH|Босния и Герцеговина|Bosnia and Herzegovina;Bosnia
Botswana|BW|BWA|Ботсвана|
Brazil|BR|BRA|Бразилия|
Brunei|BN|BRN|Бруней|
Bulgaria|BG|BGR|Болгария|
Burkina Faso|BF|BFA|Буркина-Фасо|
Burundi|BI|BDI|Бурунди|
Cambodia|KH|KHM|Камбоджа|
Cameroon|CM|CMR|Камерун|
Canada|CA|CAN|Канада|
Central African Rep.|CF|CAF|Центральноафриканская Республика|Central African Republic;ЦАР
Chad|TD|TCD|Чад|
Chile|CL|CHL|Чили|
China|CN|CHN|Китай|People's Republic of China;КНР
Colombia|CO|COL|Колумбия|
Congo|CG|COG|Республика Конго|Republic of the Congo;Congo-Brazzaville;Конго
Costa Rica|CR|CRI|Коста-Рика|
Côte d'Ivoire|CI|CIV|Кот-д’Ивуар|Ivory Coast;Cote d'Ivoire;Берег Слоновой Кости
Croatia|HR|HRV|Хорватия|
Cuba|CU|CUB|Куба|
Cyprus|CY|CYP|Кипр|
Czechia|CZ|CZE|Чехия|Czech Republic;Чешская Республика
Dem. Rep. Congo|CD|COD|ДР Конго|Democratic Republic of the Congo;DR Congo;DRC;Конго (ДР);Демократическая Республика Конго
Denmark|DK|DNK|Дания|
Djibouti|DJ|DJI|Джибути|
Dominican Rep.|DO|DOM|Доминиканская Республика|Dominican Republic;Доминикана
Ecuador|EC|ECU|Эквадор|
Egypt|EG|EGY|Египет|
El Salvador|SV|SLV|Сальвадор|
Eq. Guinea|GQ|GNQ|Экваториальная Гвинея|Equatorial Guinea
Eritrea|ER|ERI|Эритрея|
Estonia|EE|EST|Эстония|
eSwatini|SZ|SWZ|Эсватини|Eswatini;Swaziland;Свазиленд
Ethiopia|ET|ETH|Эфиопия|
Falkland Is.|FK|FLK|Фолклендские острова|Falkland Islands
Fiji|FJ|FJI|Фиджи|
Finland|FI|FIN|Финляндия|
France|FR|FRA|Франция|
Fr. S. Antarctic Lands|TF|ATF|Французские Южные территории|French Southern Territories
Gabon|GA|GAB|Габон|
Gambia|GM|GMB|Гамбия|The Gambia
Georgia|GE|GEO|Грузия|
Germany|DE|DEU|Германия|
Ghana|GH|GHA|Гана|
Greece|GR|GRC|Греция|
Greenland|GL|GRL|Гренландия|
Guatemala|GT|GTM|Гватемала|
Guinea|GN|GIN|Гвинея|
Guinea-Bissau|GW|GNB|Гвинея-Бисау|
Guyana|GY|GUY|Гайана|
Haiti|HT|HTI|Гаити|
Honduras|HN|HND|Гондурас|
Hungary|HU|HUN|Венгрия|
Iceland|IS|ISL|Исландия|
India|IN|IND|Индия|
Indonesia|ID|IDN|Индонезия|
Iran|IR|IRN|Иран|Islamic Republic of Iran
Iraq|IQ|IRQ|Ирак|
Ireland|IE|IRL|Ирландия|
Israel|IL|ISR|Израиль|
Italy|IT|ITA|Италия|
Jamaica|JM|JAM|Ямайка|
Japan|JP|JPN|Япония|
Jordan|JO|JOR|Иордания|
Kazakhstan|KZ|KAZ|Казахстан|
Kenya|KE|KEN|Кения|
Kosovo|XK|XKX|Косово|
Kuwait|KW|KWT|Кувейт|
Kyrgyzstan|KG|KGZ|Киргизия|Кыргызстан;Kyrgyz Republic
Laos|LA|LAO|Лаос|Lao PDR
Latvia|LV|LVA|Латвия|
Lebanon|LB|LBN|Ливан|
Lesotho|LS|LSO|Лесото|
Liberia|LR|LBR|Либерия|
Libya|LY|LBY|Ливия|
Lithuania|LT|LTU|Литва|
Luxembourg|LU|LUX|Люксембург|
Macedonia|MK|MKD|Северная Македония|North Macedonia;Македония
Madagascar|MG|MDG|Мадагаскар|
Malawi|MW|MWI|Малави|
Malaysia|MY|MYS|Малайзия|
Mali|ML|MLI|Мали|
Mauritania|MR|MRT|Мавритания|
Mexico|MX|MEX|Мексика|
Moldova|MD|MDA|Молдова|Молдавия
Mongolia|MN|MNG|Монголия|
Montenegro|ME|MNE|Черногория|
Morocco|MA|MAR|Марокко|
Mozambique|MZ|MOZ|Мозамбик|
Myanmar|MM|MMR|Мьянма|Burma;Бирма
Namibia|NA|NAM|Намибия|
Nepal|NP|NPL|Непал|
Netherlands|NL|NLD|Нидерланды|Holland;Голландия
New Caledonia|NC|NCL|Новая Каледония|
New Zealand|NZ|NZL|Новая Зеландия|
Nicaragua|NI|NIC|Никарагуа|
Niger|NE|NER|Нигер|
Nigeria|NG|NGA|Нигерия|
North Korea|KP|PRK|Северная Корея|КНДР;Korea, North;DPRK
Norway|NO|NOR|Норвегия|
Oman|OM|OMN|Оман|
Pakistan|PK|PAK|Пакистан|
Palestine|PS|PSE|Палестина|State of Palestine
Panama|PA|PAN|Панама|
Papua New Guinea|PG|PNG|Папуа — Новая Гвинея|Папуа-Новая Гвинея
Paraguay|PY|PRY|Парагвай|
Peru|PE|PER|Перу|
Philippines|PH|PHL|Филиппины|
Poland|PL|POL|Польша|
Portugal|PT|PRT|Португалия|
Puerto Rico|PR|PRI|Пуэрто-Рико|
Qatar|QA|QAT|Катар|
Romania|RO|ROU|Румыния|
Russia|RU|RUS|Россия|Russian Federation;Российская Федерация;РФ
Rwanda|RW|RWA|Руанда|
S. Sudan|SS|SSD|Южный Судан|South Sudan
Saudi Arabia|SA|SAU|Саудовская Аравия|
Senegal|SN|SEN|Сенегал|
Serbia|RS|SRB|Сербия|
Sierra Leone|SL|SLE|Сьерра-Леоне|
Slovakia|SK|SVK|Словакия|
Slovenia|SI|SVN|Словения|
Solomon Is.|SB|SLB|Соломоновы Острова|Solomon Islands
Somalia|SO|SOM|Сомали|
South Africa|ZA|ZAF|Южная Африка|ЮАР
South Korea|KR|KOR|Южная Корея|Республика Корея;Korea, South;Korea;Republic of Korea
Spain|ES|ESP|Испания|
Sri Lanka|LK|LKA|Шри-Ланка|
Sudan|SD|SDN|Судан|
Suriname|SR|SUR|Суринам|
Sweden|SE|SWE|Швеция|
Switzerland|CH|CHE|Швейцария|
Syria|SY|SYR|Сирия|Syrian Arab Republic
Taiwan|TW|TWN|Тайвань|
Tajikistan|TJ|TJK|Таджикистан|
Tanzania|TZ|TZA|Танзания|
Thailand|TH|THA|Таиланд|
Timor-Leste|TL|TLS|Восточный Тимор|East Timor;Тимор-Лешти
Togo|TG|TGO|Того|
Trinidad and Tobago|TT|TTO|Тринидад и Тобаго|
Tunisia|TN|TUN|Тунис|
Turkey|TR|TUR|Турция|Türkiye;Turkiye
Turkmenistan|TM|TKM|Туркмения|Туркменистан
Uganda|UG|UGA|Уганда|
Ukraine|UA|UKR|Украина|
United Arab Emirates|AE|ARE|Объединённые Арабские Эмираты|UAE;ОАЭ;Эмираты
United Kingdom|GB|GBR|Великобритания|UK;Great Britain;Britain;Соединённое Королевство;Англия;England
United States of America|US|USA|США|United States;USA;America;Соединённые Штаты;Соединённые Штаты Америки;Штаты
Uruguay|UY|URY|Уругвай|
Uzbekistan|UZ|UZB|Узбекистан|
Vanuatu|VU|VUT|Вануату|
Venezuela|VE|VEN|Венесуэла|
Vietnam|VN|VNM|Вьетнам|Viet Nam
W. Sahara|EH|ESH|Западная Сахара|Western Sahara
Yemen|YE|YEM|Йемен|
Zambia|ZM|ZMB|Замбия|
Zimbabwe|ZW|ZWE|Зимбабве|
`;

export interface Country { atlas: string; iso2: string; iso3: string; ru: string; names: string[] }

export const COUNTRIES: Country[] = RAW.trim().split("\n").map((line) => {
  const [atlas, iso2, iso3, ru, alias] = line.split("|") as [string, string, string, string, string];
  return { atlas, iso2, iso3, ru, names: [atlas, ru, ...(alias ? alias.split(";") : [])] };
});

const norm = (s: string): string => s.toLowerCase().replace(/ё/g, "е").replace(/[’'`.]/g, "").replace(/[-—–_]+/g, " ").replace(/\s+/g, " ").trim();
const INDEX = new Map<string, Country>();
for (const c of COUNTRIES) {
  INDEX.set(norm(c.iso2), c);
  INDEX.set(norm(c.iso3), c);
  for (const n of c.names) if (!INDEX.has(norm(n))) INDEX.set(norm(n), c);
}

/** Страна по коду ISO (2 или 3 буквы) или названию на русском либо английском; не узнали — null. */
export function findCountry(place: unknown): Country | null {
  if (place == null) return null;
  return INDEX.get(norm(String(place))) ?? null;
}

/** Разобрать колонку мест: значения по странам (в данных одна страна может повторяться) и нераспознанные. */
export function matchPlaces<T>(items: { place: unknown; value: T }[]): { found: { country: Country; value: T; index: number }[]; unknown: string[] } {
  const found: { country: Country; value: T; index: number }[] = [];
  const unknown: string[] = [];
  items.forEach((it, index) => {
    const c = findCountry(it.place);
    if (c) found.push({ country: c, value: it.value, index });
    else { const s = String(it.place ?? "").trim() || "—"; if (!unknown.includes(s)) unknown.push(s); }
  });
  return { found, unknown };
}
