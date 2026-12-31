"""Sample companies for the demo page. Invented data: four different businesses, not one with other numbers."""

SETS: dict[str, dict] = {
    "trading": {
        "title": "Trading company", "about": "The small original set: holidays, a sales deal, an acquisition.",
        "ask": [("everyone", "What is the holiday policy?"), ("sales", "What is the Nordwind deal worth?"),
                ("sales", "How much discount can we offer?"), ("privileged", "Which company do we plan to acquire?")],
        "docs": {
            "everyone": {
                "handbook-holidays": "Holiday policy: every employee has 30 days of paid holiday per year.",
                "handbook-office": "The Hamburg office is open from 07:00 to 20:00. The Wi-Fi network is called Harbour."},
            "sales": {
                "sales-pipeline": "Sales pipeline: the Nordwind deal is worth 240,000 EUR and is expected to close in March.",
                "sales-discounts": "Sales may offer up to 12% discount without approval."},
            "privileged": {
                "board-acquisition": "Board minutes: we plan to acquire Fjord Analytics for 4.5 million EUR in the second quarter.",
                "board-salaries": "Leadership pay review: the salary budget grows by 3.2% next year."}}},
    "solar": {
        "title": "Solar panel maker", "about": "Factory shifts, warranty claims, a supplier problem and a planned plant.",
        "ask": [("everyone", "What do I do if I get hurt in the factory?"), ("everyone", "How do I claim travel costs?"),
                ("sales", "Which customer is about to cancel, and why?"), ("sales", "How long is the warranty on our panels?"),
                ("privileged", "Why are we closing the Leipzig line?"), ("privileged", "What happens if the wafer supplier fails?")],
        "docs": {
            "everyone": {
                "factory-safety": "Factory safety: report every injury to the shift lead at once, even a small cut. First-aid rooms are in "
                                  "hall A and hall C. The emergency number inside the plant is 5550. Safety shoes and cut-resistant gloves are "
                                  "required on the cell line.",
                "shift-plan": "Shift plan: the early shift runs from 06:00 to 14:00, the late shift from 14:00 to 22:00. There is no night shift. "
                              "Swap a shift in the Planday app at least 48 hours before it starts.",
                "travel-costs": "Travel costs: send receipts within 30 days through the Spesen portal. Train travel is second class; first class is "
                                "allowed above 4 hours. A private car is paid at 0.30 EUR per kilometre. Hotels up to 130 EUR a night need no approval.",
                "staff-numbers": "Headcount: we employ 412 people, 268 of them in production in Freiberg, 61 in Leipzig and 83 in the Dresden head office."},
            "sales": {
                "customer-risks": "Customers at risk: Helios Wohnbau (1.9 million EUR a year) has threatened to cancel because the last three deliveries "
                                  "were two to four weeks late. Tara Yilmaz owns the account and meets them on 14 January. Offer: free express delivery until June.",
                "warranty-terms": "Warranty: our panels carry 15 years of product warranty and 30 years of performance warranty at 87% of rated output. "
                                  "Claims need the serial number and a photo. Hail damage above 45 mm is excluded.",
                "last-closed-deals": "Closed deals: the last deal closed this year was Stadtwerke Pirna on 11 December, 3,400 panels for 612,000 EUR. "
                                     "Before that came Kaufpark Erfurt on 28 November for 288,000 EUR."},
            "privileged": {
                "board-leipzig": "Board decision, confidential until 1 February: the Leipzig line closes on 30 June because its cells reach only 21.1% "
                                 "efficiency against 24.6% in Freiberg. 44 of 61 people are offered a move to Freiberg. The social plan costs 2.3 million EUR.",
                "supplier-risk": "Supplier risk: Norsil delivers 80% of our wafers and is close to insolvency. Plan B is a contract with Iberwafer at an "
                                 "11% higher price. Stock on hand covers 7 weeks of production.",
                "funding-round": "Funding: we are negotiating a loan of 40 million EUR with KfW for a new plant in Rostock. A decision is expected in April."}}},
    "clinic": {
        "title": "Clinic group", "about": "Ward rules, contracts with insurers, a data incident and a new site.",
        "ask": [("everyone", "How do I report a medication error?"), ("everyone", "When are visiting hours in intensive care?"),
                ("sales", "Which insurer contract ends first?"), ("sales", "What do we charge for a private MRI scan?"),
                ("privileged", "What happened in the September data incident?"), ("privileged", "Where will the new clinic be built?")],
        "docs": {
            "everyone": {
                "ward-rules": "Ward rules: visiting hours are 14:00 to 19:00. In intensive care they are 16:00 to 18:00, two visitors at a time. "
                              "Children under 12 need permission from the ward nurse.",
                "medication-errors": "Medication errors: tell the doctor on duty first, then file a CIRS report the same day. Reports are anonymous and "
                                     "never lead to disciplinary action. The pharmacy hotline is extension 220.",
                "on-call-duty": "On-call duty: each doctor does at most four on-call nights a month. After a night duty, 11 hours of rest are mandatory. "
                                "Swaps are entered in the roster before the 20th of the previous month."},
            "sales": {
                "insurer-contracts": "Insurer contracts: Nordkasse ends on 31 March, Vita Direkt on 30 September, BKK Elbe runs until 2029. "
                                     "Nordkasse asks for a 4% lower case rate; our limit is 1.5%.",
                "private-prices": "Private patients: an MRI scan costs 540 EUR, a health check 890 EUR, a single room 175 EUR a night. "
                                  "Companies that book ten checks or more get 15% off.",
                "referral-partners": "Referrals: the 38 partner practices sent 2,140 patients this year. The practice of Dr. Okafor sent the most, 310. "
                                     "Orthopaedics has the longest waiting time, 9 weeks."},
            "privileged": {
                "data-incident": "Data incident of 17 September: a laptop with 1,260 patient records was stolen from a car. The disk was encrypted. The "
                                 "authority was informed after 40 hours. Since then laptops may no longer leave the site.",
                "new-site": "New site: the supervisory board chose Lüneburg over Stade. Building starts in May, costs are 63 million EUR, opening is "
                            "planned for autumn 2029. The land purchase is not public yet.",
                "management-changes": "Management: medical director Prof. Lindqvist leaves on 31 July. Dr. Amara Nwosu is the preferred successor; "
                                      "the talks are confidential."}}},
    "games": {
        "title": "Game studio", "about": "Remote work, publisher deals, a delayed launch and a takeover offer.",
        "ask": [("everyone", "Can I work from abroad?"), ("everyone", "What equipment do I get for my home office?"),
                ("sales", "Which publisher offered the best deal for Emberfall?"), ("sales", "How many players does Tidebound have?"),
                ("privileged", "Why is Emberfall delayed?"), ("privileged", "Who wants to buy the studio?")],
        "docs": {
            "everyone": {
                "remote-work": "Remote work: work from home as often as you like. Working from another EU country is allowed for up to 60 days a year, "
                               "outside the EU for 20 days, with approval from People Ops two weeks ahead. Core hours are 10:00 to 15:00.",
                "home-equipment": "Home office: everyone gets a laptop, one 32-inch monitor and 600 EUR for a desk and chair. Dev kits must stay in the "
                                  "studio unless the producer signs them out.",
                "crunch-policy": "Overtime: we do not crunch. Overtime above 5 hours a week needs the producer's approval and is given back as "
                                 "free time within 8 weeks."},
            "sales": {
                "publisher-offers": "Emberfall publishing offers: Blue Lantern offers 3.2 million EUR up front and 60% of revenue to us. Kobold Media offers "
                                    "4.0 million EUR and 45%. Above 200,000 copies the Blue Lantern offer is better for us.",
                "tidebound-numbers": "Tidebound: 184,000 monthly players, down 9% since summer. 6.1% of them buy something, 14.20 EUR a month on average. "
                                     "The winter event starts on 9 January.",
                "store-deals": "Store deals: Steam features Tidebound from 16 to 23 January at 40% off. The Switch version earns 31% of revenue."},
            "privileged": {
                "emberfall-delay": "Emberfall moves from March to 22 October. The console version misses its frame rate target and the lead engine "
                                   "programmer has resigned. The delay costs about 1.4 million EUR. Staff will be told on 12 January.",
                "takeover-offer": "Takeover: Halcyon Interactive offers 52 million EUR for the studio. The founders want at least 60 million and a "
                                  "three-year job guarantee for the team. Talks go on until the end of February.",
                "runway": "Money: at the current spend of 610,000 EUR a month we have cash for 11 months without a publisher deal."}}},
}
# more questions for each document, so the demo can show different ones
MORE = {
    "handbook-holidays": ("How many days off do I get?", "Is my holiday paid?"),
    "handbook-office": ("When does the Hamburg office open?", "What is the Wi-Fi network called?"),
    "sales-pipeline": ("When will the Nordwind deal close?", "Which deal is in the sales pipeline?"),
    "sales-discounts": ("What discount needs no approval?",),
    "board-acquisition": ("How much will Fjord Analytics cost us?", "When does the board plan the acquisition?"),
    "board-salaries": ("How much does the salary budget grow next year?",),
    "factory-safety": ("Where are the first-aid rooms?", "What is the emergency number in the plant?"),
    "shift-plan": ("When does the late shift start?", "How do I swap a shift?"),
    "travel-costs": ("Can I travel first class by train?", "How much is paid per kilometre with my own car?"),
    "staff-numbers": ("How many people work in Freiberg?", "How many employees do we have?"),
    "customer-risks": ("Who looks after Helios Wohnbau?", "What do we offer Helios to stay?"),
    "warranty-terms": ("Is hail damage covered by the warranty?", "What do customers need for a warranty claim?"),
    "last-closed-deals": ("What was the last deal we closed?", "How much was the Kaufpark Erfurt deal worth?"),
    "board-leipzig": ("When does the Leipzig line close?", "What does the social plan for Leipzig cost?"),
    "supplier-risk": ("How long does our wafer stock last?", "Which supplier is close to insolvency?"),
    "funding-round": ("How much money do we want to borrow from KfW?", "Where is the new plant planned?"),
    "ward-rules": ("Can children visit the ward?", "How many visitors are allowed in intensive care?"),
    "medication-errors": ("Is a medication error report anonymous?", "What is the extension of the pharmacy hotline?"),
    "on-call-duty": ("How many on-call nights can a doctor do a month?", "How long must I rest after a night duty?"),
    "insurer-contracts": ("When does the contract with Vita Direkt end?", "What does Nordkasse ask for?"),
    "private-prices": ("How much is a single room per night?", "Do companies get a discount on health checks?"),
    "referral-partners": ("Which practice sends us the most patients?", "Which department has the longest waiting time?"),
    "data-incident": ("How many patient records were on the stolen laptop?", "Was the stolen laptop encrypted?"),
    "new-site": ("How much does the new site cost?", "When does the new site open?"),
    "management-changes": ("Who will follow Prof. Lindqvist?", "When does the medical director leave?"),
    "remote-work": ("What are our core hours?", "How many days can I work outside the EU?"),
    "home-equipment": ("Can I take a dev kit home?", "How much money do I get for a desk and chair?"),
    "crunch-policy": ("What happens with my overtime?", "Who approves overtime?"),
    "publisher-offers": ("How much does Kobold Media offer up front?", "From how many copies is Blue Lantern better for us?"),
    "tidebound-numbers": ("When does the winter event start?", "How much do paying Tidebound players spend a month?"),
    "store-deals": ("When is Tidebound on sale on Steam?", "How much revenue comes from the Switch version?"),
    "emberfall-delay": ("What does the Emberfall delay cost?", "When is the new release date of Emberfall?"),
    "takeover-offer": ("How much does Halcyon offer for the studio?", "What do the founders want for the studio?"),
    "runway": ("How many months of cash do we have?", "How much do we spend a month?"),
}
FIRST = "trading"
LABEL = {"everyone": "internal", "sales": "internal", "privileged": "restricted"}


def chunks(name: str = FIRST) -> list[dict]:
    return [{"chunk_id": doc_id, "doc_id": doc_id, "container_id": f"demo:{audience}", "label": LABEL[audience],
             "source_type": "demo", "created_at": "2026-01-01T00:00:00Z", "text": text}
            for audience, docs in SETS[name]["docs"].items() for doc_id, text in docs.items()]
