"""Physical movement, maintenance and industrial advancement are distinct."""
import unittest

from faiThink.core.continuity import Continuity


class Activity(unittest.TestCase):
    def test_unfinished_routes_can_reverse_across_three_teams(self):
        def replay(interruption=None):
            seen=Continuity()
            for i,(x,dest,site) in enumerate(((60,300,"mine"),(32,-300,"silo"),(64,360,"front"),
                                               (89,360,"front"),(58,-300,"silo"))):
                tick=i*300
                if interruption and i==2:
                    seen.add(tick-10,interruption,{"verified":True,"key":"mine:place"})
                step=dict(name="walk_to",project=site,expect=dict(pos=[x,0],destination=[dest,0]))
                seen.add(tick,"intent",dict(step=step))
                seen.add(tick+200,"result",dict(verified=True))
            return seen.result()
        report=replay()
        self.assertEqual(len(report["diverted_approaches"]),3)
        self.assertEqual(report["repeated_diversions"],[
            dict(start=200,end=1400,project="silo",legs=5,away=91)])
        self.assertFalse(replay("result")["repeated_diversions"])
        self.assertFalse(replay("start")["repeated_diversions"])

    def test_verified_reflex_retreat_does_not_reset_the_walking_clock(self):
        seen=Continuity()
        for i in range(12):
            job="reflex" if i%2 else "workshop"
            sent=i*300
            seen.add(sent,"intent",dict(step=dict(name="walk_to",project=job,expect=dict(pos=[12,i]))))
            if not i%2:
                seen.add(sent+170,"intent",dict(control=["cancel","stop_walk"]))
                seen.add(sent+240,"result",dict(control="cancel"))
            seen.add(sent+300,"result",dict(verified=i%2==1,sent_tick=sent,
                                            failure="interrupted" if not i%2 else None))
        seen.add(3650,"result",dict(key="power:place",verified=True))
        seen.add(3700,"intent",dict(step=dict(name="walk_to",project="power")))
        seen.add(3830,"result",dict(verified=True,sent_tick=3700))
        report=seen.result()
        self.assertEqual(len(report["walk_only_45s"]),1)
        run=report["longest_walk_series"]
        self.assertEqual((run["legs"],run["seconds"],run["retreats"],run["interruptions"]),(12,60,6,6))

    def test_interrupted_pickup_counts_across_successful_shelter_walks(self):
        seen=Continuity()
        for i in range(7):
            seen.add(i*600,"result",dict(key="recovery:pickup",verified=False,failure="interrupted"))
            seen.add(i*600+100,"result",dict(key="reflex:walk",verified=True))
        seen.add(4100,"result",dict(key="recovery:pickup",verified=True))
        seen.add(4200,"result",dict(key="recovery:pickup",verified=False))
        seen.add(4300,"result",dict(key="recovery:pickup",verified=False))
        seen.add(4400,"start",{})
        seen.add(4500,"result",dict(key="recovery:pickup",verified=False))
        seen.add(7800,"result",dict(key="recovery:pickup",verified=False))
        seen.add(7900,"result",dict(key="recovery:pickup",verified=False))
        self.assertEqual(seen.result()["repeated_failures"],[
            dict(key="recovery:pickup",start=0,end=3600,attempts=7,last_failure="interrupted",verified_at=4100)])

    def test_short_stop_retains_observed_handcraft_count(self):
        seen=Continuity()
        for t,n in ((1,3),(630,2),(1250,1),(1895,0)):
            seen.add(t,"activity",dict(pos=[4,3],surface="nauvis",queue={"gun-turret":n}))
        seen.add(2104,"activity",dict(pos=[13,8],surface="nauvis"))
        data=seen.result()
        self.assertEqual(data["stationary_60s"],[])
        self.assertEqual(data["longest_stationary"]["observed_work"],{"queue_reduced:gun-turret":3})
        self.assertEqual(data["longest_stationary"]["start"],1)

    def test_repeated_refuelling_does_not_reset_stationary_clock(self):
        seen=Continuity()
        for i in range(22):
            t=i*900
            seen.add(t,"snapshot",dict(surface="nauvis",pos=[i%2,0]))
            if i in (8,16):
                seen.add(t,"result",dict(verified=True,key="boiler:fuel:coal"))
        stats=seen.result()
        self.assertEqual(stats["longest_stationary_s"],315)
        self.assertEqual(stats["stationary_60s"][0]["verified"],2)
        self.assertEqual(stats["longest_unverified_s"],120)

    def test_reconnect_pause_and_missing_frames_split_samples(self):
        seen=Continuity()
        for tick,opts in ((0,{}),(900,{}),(1800,dict(paused=True)),(18000,{}),
                          (18900,dict(mode="blind")),(36000,{}),(41000,{}),(41900,{})):
            seen.add(tick,"snapshot",dict(pos=[0,0],**opts))
        stats=seen.result()
        self.assertEqual(stats["longest_stationary_s"],15)
        self.assertEqual(stats["longest_unverified_s"],15)
        self.assertEqual(stats["observation_breaks"],1)
        self.assertEqual(stats["stationary_60s"],[])

    def test_live_mining_is_observable_inside_a_single_long_action(self):
        seen=Continuity()
        for i in range(15):
            seen.add(i*300,"activity",dict(pos=[1.2,.8],surface="nauvis",
                     mining=["stone",4*i],queue={"rail":max(0,11-i)}))
        first=seen.result()["stationary_60s"][0]
        self.assertEqual(first["seconds"],70)
        self.assertEqual(first["observed_work"],{"mined:stone":56,"queue_reduced:rail":11})
        self.assertEqual(first["verified"],0)

    def test_movement_does_not_count_failed_actions_as_verified(self):
        seen=Continuity()
        for i in range(6):
            seen.add(i*900,"snapshot",dict(pos=[i*16,0]))
            seen.add(i*900,"result",dict(verified=False))
        self.assertEqual(seen.result()["longest_unverified_s"],75)
