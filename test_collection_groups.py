import hashlib
import os
import subprocess
import sys
import json
import unittest

class GroupMappingTests(unittest.TestCase):
    def test_groups_are_separate_and_expected_overlap(self):
        from config import COLLECTIONS
        self.assertEqual(COLLECTIONS["british"]["creators"], ["alexandrabrown__","jwarnockk","hannahtrenches","marymccarths","leahballlifts","lucyge0rgia","zoerae","conagh_kat","ekinsuofficial","emilyannwillcox","lialiagla","becstewart__"])
        self.assertEqual(COLLECTIONS["running"]["creators"], ["happywithmeg","savannahsachdev","lizzie.ramey","chelseatrevor","anyaculling","miglesiasx","hollyjobrooks","leahballlifts","dailydoseof.rose","amira_rajab","eatlizabeth","megsquats","worth.fit","sophiegraceholmes","zoerae","nicosheri","caitiejune_","conagh_kat","emilyannwillcox","holland.scattergood","mattchoi_6","lifewith.leila","ashleycuello_","hannahjanedearden","fmhxm","raahavy_","owenpedz","celinastephens0n","christina.hardway","sophiewaatt","magdalenellison","mashasthenics"])
        self.assertEqual(set(COLLECTIONS["british"]["creators"]) & set(COLLECTIONS["running"]["creators"]), {"leahballlifts", "zoerae", "conagh_kat", "emilyannwillcox"})
        self.assertNotEqual(COLLECTIONS["british"]["id_sha256"], COLLECTIONS["running"]["id_sha256"])
        for spec in COLLECTIONS.values():
            self.assertEqual(hashlib.sha256(spec["id"].encode("utf-8")).hexdigest(), spec["id_sha256"])

    def test_group_selector(self):
        for group, expected in (("british", "British"), ("running", "Running Influencers")):
            result = subprocess.check_output([sys.executable, "-c", "from config import COLLECTION_NAME; print(COLLECTION_NAME)"], env={**os.environ, "IG_COLLECTION_GROUP":group}, text=True)
            self.assertEqual(result.strip(), expected)

