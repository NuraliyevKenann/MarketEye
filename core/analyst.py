import yfinance as yf
import numpy as np


def get_analyst(symbol):
    ticker=yf.Ticker(symbol)
    analyst_price_targets=ticker.analyst_price_targets
    analyst={
        'target_current' : analyst_price_targets.get('current'),
        'target_high' : analyst_price_targets.get('high'),
        'target_low' : analyst_price_targets.get('low'),
        'target_mean' : analyst_price_targets.get('mean'),
        'target_median' : analyst_price_targets.get('median'),
    }

    recommendations=ticker.get_recommendations()

    analyst['strongBuy']=recommendations['strongBuy'].iloc[0]
    analyst['buy']=recommendations['buy'].iloc[0]
    analyst['hold']=recommendations['hold'].iloc[0]
    analyst['sell']=recommendations['sell'].iloc[0]
    analyst['strongSell']=recommendations['strongSell'].iloc[0]
    
    summary = analyst['strongBuy'] + analyst['buy'] + analyst['hold'] + analyst['sell'] + analyst['strongSell']
    positive = analyst['strongBuy'] + analyst['buy']
    analyst['positive_pct'] = round(positive / summary * 100, 1)

    
    trend = []
    for i in range(len(recommendations)):
        row = recommendations.iloc[i]   # строка номер i
        summary = row['strongBuy'] + row['buy'] + row['hold'] + row['sell'] + row['strongSell']
        positive = row['strongBuy'] + row['buy']
        trend.append(round(positive / summary * 100, 1))
    analyst['trend'] = trend
    
    up_down=ticker.upgrades_downgrades.head(10)
    recent = []
    for i in range(len(up_down)):
        date=up_down.index[i]
        row=up_down.iloc[i]
        item={
            'firm' : row.get('Firm'),
            'from' : row.get('FromGrade'),
            'to' : row.get('ToGrade'),
            'action' : row.get('Action'),
            'date' : date.strftime('%Y-%m-%d'),
        }
        recent.append(item)
    analyst['recent'] = recent

    upside=((analyst['target_mean'] / analyst['target_current']) - 1 ) * 100
    analyst['upside']=upside

    dispersion = (analyst['target_high'] - analyst['target_low']) / analyst['target_mean'] * 100
    analyst['dispersion']=dispersion

    momentum= trend[0] - trend[-1]
    analyst['momentum']=momentum

    # Счёт действий: сколько повышений, понижений и остальных среди последних
    upgrades = 0
    downgrades = 0
    other = 0
    for item in recent:
        if item['action'] == 'up':
            upgrades += 1
        elif item['action'] == 'down':
            downgrades += 1
        else:
            other += 1
    analyst['upgrades'] = upgrades
    analyst['downgrades'] = downgrades
    analyst['other'] = other

    return analyst


