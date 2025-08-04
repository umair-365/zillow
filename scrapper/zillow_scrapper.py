import time
import requests
import json
import scrapy
import urllib.parse
from datetime import datetime, timedelta
import math
from configuration.config import Config
from database.postgres_db import Database
from logs.logger_ import get_logger
import os


class ZillowScraper:
    schema = os.path.basename(os.path.dirname(__file__))
    logger = get_logger()

    def __init__(self):
        self.price_ranges = [(i, i + 49) for i in range(0, 10000, 50)] + [(10000, 0)]
        self.final_len = []
        self.processed_len = []
        self.debug_break = False
        self.request_time = None
        self.db = Database(self.schema)
        self.token = Config.SCRAPE_DO_TOKEN
        self.logger.info("ZillowScraper initialized successfully")

    def classify_contact(self, raw_data):
        CLASSIFICATION = {
            "OWNER": "property owner",
            "MANAGEMENT_COMPANY": "management company",
            "LISTING_AGENT": "listing agent",
            "BROKERAGE": "brokerage",
            "CURRENT_TENANT": "current tenant",
            "OWNER_TENANT": "owner-tenant",
            "DEFAULT": "management company"
        }
        try:
            property_data = raw_data.get("data", {}).get("property", {})
            contact = property_data.get("rentalListingOwnerContact")
            is_listed_by_owner = property_data.get("isListedByOwner")
            marketing = property_data.get("rentalMarketingTreatments") or []
            ab_tests = property_data.get("abTests", {})
            room = property_data.get("roomForRent", {})

            if room is None:
                room = {}

            posted_by = room.get("postedBy")
            agent_badge = contact.get("agentBadgeType") if contact else None
            business_name = contact.get("businessName") if contact else None

            def is_marketing_paid(r):
                return r and ("paid" in r or "multiFamilySalesListing" in r)

            if not contact:
                return CLASSIFICATION["DEFAULT"]

            is_r4r_srp = ab_tests.get("RE_R4R_SRP") == "ON"

            if is_listed_by_owner or (posted_by == "owner" and is_r4r_srp):
                return CLASSIFICATION["OWNER"]
            elif posted_by and posted_by != "unknown" and is_r4r_srp:
                if posted_by == "owner resident":
                    return CLASSIFICATION["OWNER_TENANT"]
                elif posted_by == "agent":
                    return CLASSIFICATION["LISTING_AGENT"]
                else:
                    return CLASSIFICATION["CURRENT_TENANT"]
            elif is_marketing_paid(marketing):
                return CLASSIFICATION["MANAGEMENT_COMPANY"]
            elif agent_badge in ["Agent", "Premier Agent"]:
                return CLASSIFICATION["LISTING_AGENT"]
            elif business_name:
                return CLASSIFICATION["BROKERAGE"]
            else:
                return CLASSIFICATION["DEFAULT"]

        except Exception as e:
            self.logger.error(f"Error in contact classification: {str(e)}")
            return CLASSIFICATION["DEFAULT"]

    def get_response(self, f_url, f_zpid=None, method='post', super_=False):
        """Get response from Zillow with retries"""
        retries = 3
        for attempt in range(retries):
            try:
                self.logger.info(f"Request attempt {attempt + 1} for URL: {f_url}")
                if method == 'post':
                    target_url = urllib.parse.quote(f_url)
                    _url = f"http://api.scrape.do?token={self.token}&url={target_url}"
                    value = {
                        "operationName": "ListingContactDetailsQuery",
                        "variables": {
                            "zpid": f_zpid,
                            "altId": None
                        },
                        "query": "query ListingContactDetailsQuery($zpid: ID!, $altId: ID) {viewer {roles {isLandlordLiaisonMember isLlpRenter}} property(zpid: $zpid, palsId: $altId) {zpid brokerId isHousingConnectorExclusive rentalListingOwnerReputation {responseRate responseTimeMs contactCount applicationCount isLandlordIdVerified} isFeatured isListedByOwner rentalListingOwnerContact {displayName businessName phoneNumber agentBadgeType photoUrl reviewsReceivedCount reviewsUrl ratingAverage isBrokerLocalCompliance} postingProductType postingContact {brokerName brokerageName name} postingUrl rentalMarketingTreatments building {bdpUrl buildingName housingConnector {hcLink {text}} ppcLink {text}} roomForRent {postedBy} attributionInfo {listingAttributionContact listingAgentAttributionContact}}}"
                    }
                    scrape_do_response = requests.post(_url, json=value, timeout=60)

                elif method == 'get' and not super_:
                    target_url = urllib.parse.quote(f_url)
                    _url = f"http://api.scrape.do?token={self.token}&url={target_url}"
                    scrape_do_response = requests.get(_url, timeout=60)
                    self.request_time = datetime.now()

                elif method == 'get' and super_:
                    target_url = urllib.parse.quote(f_url)
                    _url = f"http://api.scrape.do?token={self.token}&url={target_url}&super=true"
                    scrape_do_response = requests.get(_url, timeout=60)
                else:
                    return None
                if scrape_do_response.status_code == 200:
                    self.logger.info(f"Response status code: {scrape_do_response.status_code}")
                    return scrape_do_response
                else:
                    self.logger.warning(f"Non-200 response: {scrape_do_response.status_code}")

            except requests.exceptions.RequestException as e:
                self.logger.error(f"Request failed: {str(e)}")
                if attempt < retries - 1:
                    wait_time = 2 ** attempt
                    self.logger.info(f"Retrying in {wait_time} seconds...")
                    time.sleep(wait_time)
                continue
        return None

    def process_property(self, property_):
        """Process individual property data"""
        try:
            time_now = datetime.now().strftime("%d/%m/%Y %H-%M-%S")
            url__ = property_.get('detailUrl', '') if property_.get('detailUrl', '').startswith(
                'http') else 'https://www.zillow.com' + property_.get('detailUrl', '')
            price = property_.get("price", "")
            if price and self.db.check_record_exists(url__, price, time_now):
                self.logger.info('skipping property due to already exist!')
                return None
            address = property_.get("address", "")
            street = property_.get("addressStreet", "")
            city = property_.get("addressCity", "")
            state = property_.get("addressState", "")
            zipcode = property_.get("addressZipcode", "")
            statusType = property_.get("statusType", "")
            statusText = property_.get("statusText", "")
            latlong = property_.get('latLong', {})
            latitude = latlong.get('latitude', '')
            longitude = latlong.get('longitude', '')
            beds = property_.get('beds', '')

            if (not beds or beds == '0') and not property_.get('units'):
                self.logger.info("Skipping due to no bed")
                return None

            baths = property_.get('baths', '')
            area = property_.get('area', '')

            property_dict = {
                "url": url__,
                "price": price,
                "address": address,
                "street": street,
                "city": city,
                "state": state,
                "zipcode": zipcode,
                "statustype": statusType,
                "statustext": statusText,
                "latitude": latitude,
                "longitude": longitude,
                "beds": beds,
                "baths": baths,
                "area": area
            }

            lod = []
            units = property_.get('units', [])

            if units:
                for unit in units:
                    price_str = unit['price']
                    beds = unit['beds']
                    if self.db.check_record_exists(url__, price_str, time_now):
                        self.logger.info('skipping property due to already exist!')
                        continue
                    lod.append({**property_dict, **{'price': price_str, 'beds': beds}})
            else:
                lod.append(property_dict)

            if not str(property_.get('detailUrl', '')).startswith('http'):
                zpid_data = self.db.get_zpid_data(url__)

                if zpid_data and zpid_data[3] == 'management company':
                    self.logger.info("Skipping management company listing")
                    return None
                elif zpid_data and zpid_data[3] != 'management company':
                    listed_by = zpid_data[3]
                    resp_dict = json.loads(zpid_data[4])
                    zpid, lod = self.get_details(f_url=url__, f_zpid=zpid_data[2], f_lod=lod)
                else:
                    zpid, lod = self.get_details(f_url=url__, f_zpid=None, f_lod=lod)
                    listed_by, resp_dict = self.get_listed_by(zpid)
                    self.db.insert_zpid(
                        {'url': url__, 'zpid': zpid, 'listed_by': listed_by, 'resp_dict': json.dumps(resp_dict)})

                if listed_by == 'management company':
                    self.logger.info("Skipping management company listing")
                    return None

            else:
                zpid_data = self.db.get_zpid_data(url__)
                zpid = property_['zpid']

                if zpid_data and zpid_data[3] == 'management company':
                    self.logger.info("Skipping management company listing")
                    return None
                elif zpid_data and zpid_data[3] != 'management company':
                    listed_by = zpid_data[3]
                    resp_dict = json.loads(zpid_data[4])
                    zpid, lod = self.get_details(f_url=url__, f_zpid=zpid, f_lod=lod)
                else:
                    listed_by, resp_dict = self.get_listed_by(zpid)
                    self.db.insert_zpid(
                        {'url': url__, 'zpid': zpid, 'listed_by': listed_by, 'resp_dict': json.dumps(resp_dict)})

                if listed_by == 'management company':
                    self.logger.info("Skipping management company listing")
                    return None

                zpid, lod = self.get_details(f_url=url__, f_zpid=zpid, f_lod=lod)

            contact_info = resp_dict.get('data', {}).get('property', {}).get('rentalListingOwnerContact', {})
            contact_name = contact_info.get('displayName', contact_info.get('businessName'))
            contact_number = contact_info.get('phoneNumber')

            milliseconds = property_.get('hdpData', {}).get('homeInfo', {}).get("timeOnZillow")
            formatted_time = ''

            if milliseconds:
                seconds = milliseconds / 1000
                past_time = self.request_time - timedelta(seconds=seconds)
                formatted_time = past_time.strftime("%d/%m/%Y %H-%M-%S")
                self.db.update_time_on_zillow(url__, formatted_time)

            for dict_prop in lod:
                dict_prop['contact_name'] = contact_name
                dict_prop['contact_number'] = contact_number
                dict_prop["timeonzillow"] = formatted_time
                dict_prop['listed_by'] = listed_by
                dict_prop['first_scraped'] = time_now
                dict_prop['last_scraped'] = time_now
                self.db.insert_record(dict_prop)

            return len(lod)

        except Exception as e:
            self.logger.error(f"Error processing property: {str(e)}")
            return None

    def get_listed_by(self, f_zpid):
        """Get listing details"""
        try:
            contact_url = f'https://www.zillow.com/graphql/?zpid={f_zpid}'
            scrape_do_response = self.get_response(f_url=contact_url, f_zpid=f_zpid, method='post')

            if not scrape_do_response:
                self.logger.error(f"Failed to get response for zpid {f_zpid}")
                return 'Unknown', {}

            try:
                classification_ = self.classify_contact(scrape_do_response.json())
            except json.JSONDecodeError as e:
                self.logger.error(f"JSON decode error: {str(e)}")
                classification_ = 'Unknown'

            return classification_, scrape_do_response.json()

        except Exception as e:
            self.logger.error(f"Error getting listing details: {str(e)}")
            return 'Unknown', {}

    def get_details(self, f_url, f_zpid, f_lod):
        """Get listing details"""
        try:
            scrape_do_response = self.get_response(f_url=f_url, f_zpid=None, method='get', super_=True)

            if not scrape_do_response:
                self.logger.error(f"Failed to get response for url {f_url}")
                return 'Unknown', {}

            selector = scrapy.Selector(text=scrape_do_response.text)
            data = json.loads(selector.css('#__NEXT_DATA__::text').get('{}'))

            zpid = data.get('props', {}).get('pageProps', {}).get('componentProps', {}).get('initialReduxState', {}) \
                .get('gdp', {}).get('building', {}).get('zpid')

            if not f_zpid:
                f_zpid = zpid

            details = data.get('props', {}).get('pageProps', {}).get('componentProps', {}).get('initialReduxState', {}) \
                .get('gdp', {}).get('building', {}).get('amenitySummary', {}).get('buildingDetails', [])

            yearBuilt = ''
            lotSize = ''

            for detail in details:
                if 'built in' in detail.lower():
                    yearBuilt = detail.lower().replace('built in', '').strip()
                    break

            floorPlans = data.get('props', {}).get('pageProps', {}).get('componentProps', {}).get('initialReduxState',
                                                                                                  {}) \
                .get('gdp', {}).get('building', {}).get('floorPlans', [])

            for prop_dict in f_lod:
                prop_dict['yearbuilt'] = yearBuilt
                prop_dict['lotsize'] = lotSize
                price_str = prop_dict.get('price', '')

                if not price_str:
                    continue

                if prop_dict.get('baths') and prop_dict.get('area'):
                    continue

                digits_only = ''.join(ch for ch in price_str if ch.isdigit())
                clean_price = digits_only
                if floorPlans:
                    for floor in floorPlans:
                        for unit in floor.get('units', []):
                            if str(unit.get('price', '')) == clean_price:
                                prop_dict['area'] = unit.get('sqft', '')
                                prop_dict['baths'] = unit.get('baths', '')
                                break

            if 'gdpClientCache' in data.get('props', {}).get('pageProps', {}).get('componentProps', {}):
                sub_data = json.loads(
                    data.get('props', {}).get('pageProps', {}).get('componentProps', {}).get('gdpClientCache'))
                property_ = sub_data.get(
                    f'ForRentShopperPlatformFullRenderQuery{json.dumps({"zpid": int(f_zpid), "altId": None}, separators=(",", ":"))}',
                    {}).get('property', {})
                yearBuilt = property_.get('yearBuilt', '')
                lotSize = property_.get('lotSize', '')

                for prop_dict in f_lod:
                    if not prop_dict.get('yearbuilt'):
                        prop_dict['yearbuilt'] = yearBuilt
                    if not prop_dict.get('lotsize'):
                        prop_dict['lotsize'] = lotSize

            return f_zpid, f_lod

        except Exception as e:
            self.logger.error(f"Error getting listing details: {str(e)}")
            return f_zpid, f_lod

    def get_properties_by_pagination(self, range_, target):
        complete_properties = []
        page = 1
        total_pages = 1
        conversion_rate = 189.7

        max_val = math.ceil(range_[1] * conversion_rate)
        min_val = math.ceil(range_[0] * conversion_rate)

        price = {"max": max_val, "min": min_val} if range_[1] != 0 else {"max": max_val}
        mp = {"max": range_[1], "min": range_[0]} if range_[1] != 0 else {"max": range_[1]}

        temp_target = target.copy()
        link = temp_target.pop('link')
        while True:
            try:
                self.logger.info(f"Fetching page {page} for range {range_}")
                params = {
                    "pagination": {} if page == 1 else {"currentPage": page},
                    "isMapVisible": True,
                    "filterState": {
                        "sort": {"value": "priorityscore"},
                        "fr": {"value": True},
                        "fsba": {"value": False},
                        "fsbo": {"value": False},
                        "nc": {"value": False},
                        "cmsn": {"value": False},
                        "auc": {"value": False},
                        "fore": {"value": False},
                        "mf": {"value": False},
                        "land": {"value": False},
                        "manu": {"value": False},
                        "price": price,
                        "mp": mp
                    },
                    "isListVisible": True,
                    "mapZoom": 8

                }
                params = {**params, **temp_target}
                base_url = link if page == 1 else f"{link}{page}_p"

                encoded_params = urllib.parse.quote(json.dumps(params))
                full_url = f"{base_url}?searchQueryState={encoded_params}"

                request = self.get_response(f_url=full_url, f_zpid=None, method='get')

                if not request:
                    self.logger.error(f"Failed to get response for range {range_}, page {page}")
                    break

                selector = scrapy.Selector(text=request.text)
                data = json.loads(selector.css('#__NEXT_DATA__::text').get('{}'))

                try:
                    properties = data['props']['pageProps']['searchPageState']['cat1']['searchResults']['listResults']
                except KeyError as e:
                    self.logger.error(f"Missing key in response data: {str(e)}")
                    properties = []

                if not properties:
                    self.logger.info(f"No data found for range {range_}, page {page}")
                    break

                if page == 1:
                    try:
                        total_pages = data['props']['pageProps']['searchPageState']['cat1']['searchList']['totalPages']
                    except KeyError:
                        self.logger.warning("Total pages information not found")

                complete_properties += properties
                self.logger.info(f"Fetched {len(properties)} properties from page {page}")

                if page >= total_pages or self.debug_break:
                    break

                page += 1

            except Exception as e:
                self.logger.error(f"Error processing page {page}: {str(e)}")
                break

        return complete_properties

    def run(self, targets):
        """Main scraper execution"""
        try:
            for target in targets:
                self.logger.info(f'{target["usersSearchTerm"]} started!')
                for range_ in self.price_ranges:
                    self.logger.info(f"Processing price range: {range_}")
                    properties_in_range = self.get_properties_by_pagination(range_, target)

                    for property_ in properties_in_range:
                        processed_property = self.process_property(property_)
                        if processed_property:
                            self.processed_len.append(processed_property)
                            self.logger.info(f"Processed count is {len(self.processed_len)}")

            self.db.cursor.close()
            self.db.connection.close()
        except Exception as e:
            self.logger.error(f"Critical error in run method: {str(e)}")
