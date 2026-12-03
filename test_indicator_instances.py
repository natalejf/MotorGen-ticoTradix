import random

import pytest

from backend.genetic_engine import GeneticEngine,ALL_28_INDICATORS
from backend.strategy import Strategy


@pytest.mark.parametrize('name',[name for name in ALL_28_INDICATORS if name!='VWAP'])
def test_repetition_is_general_for_parameterized_indicators(name):
    engine=GeneticEngine()
    strategy=engine.create_random_strategy('EURUSD','15m',[name],['MARKET'],['ATR_CLASSIC'],
        min_indicators=2,max_indicators=2,rng=random.Random(42))
    keys={engine._instance_key(c) for c in strategy.buy_conditions+strategy.sell_conditions}
    assert len(keys)==2
    assert all(c.indicator==name for c in strategy.buy_conditions+strategy.sell_conditions)
    restored=Strategy.from_dict(strategy.to_dict())
    assert [c.to_dict() for c in restored.buy_conditions]==[c.to_dict() for c in strategy.buy_conditions]


def test_four_parameter_instances_survive_crossing_and_mutation():
    engine=GeneticEngine();rng=random.Random(9)
    parents=[engine.create_random_strategy('EURUSD','1h',['EMA'],['MARKET'],['ATR_CLASSIC'],
        min_indicators=4,max_indicators=4,rng=rng) for _ in range(2)]
    for generation in range(2,12):
        child=engine.crossover(*parents,generation=generation)
        child=engine.mutate(child,['EMA'],['MARKET'],['ATR_CLASSIC'])
        engine.repair_indicator_instances(child,['EMA'],4,4,rng)
        keys={engine._instance_key(c) for c in child.buy_conditions+child.sell_conditions}
        assert len(keys)==4
        for condition in child.buy_conditions+child.sell_conditions:
            if condition.target_type=='indicator' and condition.target_indicator!='PRICE':
                assert (condition.target_indicator,__import__('json').dumps(condition.target_params,sort_keys=True)) in keys
        parents=[parents[1],child]


def test_repeated_atr_can_compare_real_periods_instead_of_only_testing_positive_atr():
    engine=GeneticEngine()
    strategy=engine.create_random_strategy('XAUUSD','15m',['ATR'],['MARKET'],['ATR_CLASSIC'],
        min_indicators=2,max_indicators=2,rng=random.Random(42))
    assert any(c.target_indicator=='ATR' and c.target_params['period']!=c.params['period'] for c in strategy.buy_conditions)


def test_fixed_ranges_do_not_invent_parameter_values_to_fill_slots():
    engine=GeneticEngine();engine.param_ranges={'EMA':{'period':{'values':[20]}}}
    with pytest.raises(ValueError,match='configuraciones distintas'):
        engine.create_random_strategy('EURUSD','1h',['EMA'],['MARKET'],['ATR_CLASSIC'],min_indicators=2,max_indicators=2,rng=random.Random(3))


def test_fewer_available_variants_respect_requested_minimum_without_spurious_failure():
    engine=GeneticEngine()
    for seed in range(5):
        strategy=engine.create_random_strategy('EURUSD','1h',['RSI'],['MARKET'],['ATR_CLASSIC'],rng=random.Random(seed))
        assert 2<=len(strategy.buy_conditions)<=5


def test_mutation_repair_keeps_custom_period_grid():
    engine=GeneticEngine();engine.param_ranges={'EMA':{'period':{'values':[10,20,30,40]}}}
    rng=random.Random(5)
    strategy=engine.create_random_strategy('EURUSD','1h',['EMA'],['MARKET'],['ATR_CLASSIC'],min_indicators=4,max_indicators=4,rng=rng)
    strategy.buy_conditions[0].params['period']=27
    engine.repair_indicator_instances(strategy,['EMA'],4,4,rng)
    assert {c.params['period'] for c in strategy.buy_conditions+strategy.sell_conditions}=={10,20,30,40}
