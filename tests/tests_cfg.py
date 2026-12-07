CFG = {
    "max_trials": 12,
    "tech_reference": {"buy_th": 0.32},
    "grid": {"combined": {"w_n": [0.2, 0.4], "half_life": [2, 5], "buy_th": [0.32, 0.40]},
             "news_only": {"half_life": [2, 5], "buy_th": [0.30, 0.50]}},
    "selection": {"min_trades": 50},
    "acceptance": {"min_delta_net_return": 0.02, "require_pf_not_lower": True,
                   "ci_level": 0.90, "block": 10, "n_boot": 300, "seed": 42},
    "final": {"lock_path": "x"},
}
