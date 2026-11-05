
ADDING NEW HOLDING RECORDS TO LIBRIS
====================================

Authenticate and obtain bearer id (valid for 10 hours):

Production:
curl -X POST -d 'client_id=<your client id>&client_secret=<your client secret>&grant_type=client_credentials' https://login.libris.kb.se/oauth/token'

Staging:
curl -X POST -d 'client_id=xxxxx&client_secret=xxxxx&grant_type=client_credentials' https://login-stg.libris.kb.se/oauth/token'

======

Create a new item (holding) request:

BASE_URL: https://libris.kb.se/data (PROD), https://libris-stg.kb.se/data (STAGING)

Note the TEMPIDs and that the old Libris ID will need to be replaced with the new ID (if needed, needs to be checked for each request).

Working example:

curl --request POST \
  --url <BASE_URL> \
  --header 'Authorization: Bearer <bearer_id>' \
  --header 'Content-Type: application/ld+json' \
  --header 'User-Agent: cth-ipac/1.0' \
  --header 'XL-Active-Sigel: Zipa' \
  --data '{
  "@graph": [
    {
      "@id": "https://id.kb.se/TEMPID",
      "@type": "Record",
      "mainEntity": {
        "@id": "https://id.kb.se/TEMPID#it"
      }
    },
    {
      "@id": "https://id.kb.se/TEMPID#it",
      "@type": "Item",
      "heldBy": {
        "@id": "https://libris.kb.se/library/Zipa"
      },
      "itemOf": {
        "@id": "https://libris-stg.kb.se/cwpvzgrp2ddg0gg#it"
      },
      "hasComponent": [
        {
          "@type": "Item",
          "heldBy": {
            "@id": "https://libris.kb.se/library/Zipa"
          },
          "shelfMark": {
            "@type": "ShelfMark",
            "label": ["V419 Brenner"]
          },
          "cataloguersNote": ["9957"]
        }
      ],
      "isPrimaryTopicOf": [
        {
          "uri": [
            "https://ipac.lib.chalmers.se/chalmers-kat65/ipac/view.jsf?catId=1&pos=9957"
          ],
          "@type": "Document",
          "marc:publicNote": ["Katalogkort"]
        }
      ]
    }
  ]
}'

===================
