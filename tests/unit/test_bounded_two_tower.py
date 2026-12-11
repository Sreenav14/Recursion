import unittest

from benchmarks.bounded_two_tower import rankings,train_towers


class BoundedTwoTowerTests(unittest.TestCase):
    def test_two_towers_train_reproducibly(self):
        pairs=[(0,0),(1,1),(2,2)]
        first=train_towers((0,1,2,3),pairs,epochs=1)
        trained=train_towers((0,1,2,3),pairs,epochs=5)
        self.assertNotEqual(first[0],trained[0])
        self.assertNotEqual(first[1],trained[1])
        self.assertEqual(trained,train_towers((0,1,2,3),pairs,epochs=5))

    def test_training_and_both_baselines_exclude_identical_seen_items(self):
        packet={"catalog":[0,1,2,3],"training":[[0,0],[1,1],[2,2]],"queries":[[0,[0]],[1,[1]]]}
        for name in ("popularity","item-item","two-tower"):
            self.assertEqual([set(r) for r in rankings(packet,mode=name)],[{"1","2","3"},{"0","2","3"}])
        with self.assertRaises(ValueError):
            rankings(packet | {"protected_labels":[2,0]})

