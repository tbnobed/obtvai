import unittest
from app.asset_editorial_role import curator_role


class EditorialRoles(unittest.TestCase):
    def test_source_folder_is_evidence_not_filename(self):
        for folder in [r'Post Production\Series\Praise\Spot Broll', r'Praise\B-ROLL\FX6-ZAPATA', 'CAM C', 'E CAM', 'B-ROLL SEG 1']:
            self.assertEqual(curator_role({'FolderPath':{'values':[folder]}}),('source',False))
        self.assertEqual(curator_role({'Name':'PRS_20250416_BRL_FX6_0248_JLC'}),('unclassified',False))

    def test_program_evidence_and_air_status_are_independent(self):
        episode={'TBN_BXFContentType': 'ProgramContent', 'TBN_EpisodeTitle':'A full program'}
        self.assertEqual(curator_role({**episode,'AssetStatus':'Approved for Air'}),('episode',False))
        self.assertEqual(curator_role({**episode,'AssetStatus':'Not aired'}),('episode',True))
        self.assertEqual(curator_role({'AssetStatus':'Not aired'}),('unclassified',False))
        self.assertEqual(curator_role({**episode,'FolderPath':'B-ROLL'}),('unclassified',False))
