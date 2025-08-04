from scrapper.zillow_scrapper import ZillowScraper

if __name__ == "__main__":
    targets = [
        {"mapBounds": {
            "west": -122.43317123828126,
            "east": -120.97748276171876,
            "south": 36.69606527323015,
            "north": 37.680671531375026
        },
            "regionSelection": [{"regionId": 3136, "regionType": 4}],
            "usersSearchTerm": "Santa Clara County CA",
            'link': 'https://www.zillow.com/santa-clara-county-ca/rentals/'},
        {"mapBounds": {
            "west": -122.26993402978516,
            "east": -122.08797297021485,
            "south": 37.402658231009795,
            "north": 37.51602837912778
        },
            "regionSelection": [{"regionId": 39748, "regionType": 6}],
            "usersSearchTerm": "Menlo Park CA",
            'link': 'https://www.zillow.com/menlo-park-ca/rentals/'}

    ]
    scraper = ZillowScraper()
    scraper.run(targets)
