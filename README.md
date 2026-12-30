# Trader

A personal trading workspace that runs on your own computer: charts, strategy testing, simulation accounts, and an AI
assistant that uses your own Anthropic, Gemini, OpenAI or Qwen key.

Trading is simulated unless you connect [Moomoo](#connect-moomoo). Real-money orders are off until you switch them on, and each
one waits for your approval.

## Install on Windows

1. Open the [latest release](https://github.com/jdraj/trader/releases/latest) and download `Trader-Setup-x.y.z.exe`.
2. Run it. Windows warns that the publisher is unknown, because the installer isn't code-signed. Choose **More info**, then
   **Run anyway**.

If you used Trader before with `run.py`, choose **Bring over my data** on the first start and pick your old folder.

**Closing the window** leaves Trader running next to the clock, so alerts, stop losses and strategies keep working. To quit, right-click its icon
there. Under **Settings, This app** you can change this, or let Trader start with Windows.

**Updates:** Trader checks for a new version when it starts and every few hours. Click **Download**, then **Restart to update**, under
**Settings, This app**. You can also check there yourself. Nothing is downloaded until you ask. A downloaded update also installs when
you close Trader.

## Run it without installing

On a Mac or Linux, or to run it from the code:

1. Install [Python](https://www.python.org/downloads/) 3.11 or newer.
2. On this repository's page, choose **Code**, then **Download ZIP**, and unzip it.
3. Open a terminal in the unzipped folder and run `python3 run.py` (`python run.py` on Windows).

The first start takes a few minutes while it installs what it needs. After that your browser opens at
`http://127.0.0.1:8787`. Keep the terminal window open while you use the app, and press Ctrl+C there to stop it.

To use the assistant, open **Settings** and add a key from [Claude Console](https://platform.claude.com/settings/keys) or
[Google AI Studio](https://aistudio.google.com/apikey), [OpenAI](#use-chatgpt), or a [Qwen Cloud](#use-qwen) key. You pay the provider directly for what you use. Everything else
works without a key.

## What it does

- **Charts** with indicators, and stop loss and take profit lines you can drag. Show up to four at once, each with its own symbol
  and time frame, and save the arrangement as a layout. Draw price levels, trend lines, rays, channels, boxes, Fibonacci
  retracements, vertical lines and text, or measure a move. Click a drawing to move it, colour it or delete it.
- **Analyze**: with one click, the assistant finds the trend, support and resistance, trend lines and Fibonacci retracements on the chart,
  draws the few that matter and explains them. See [how it works and what it costs](#analyze-a-chart).
- **Live prices** on the chart, the watchlist and company pages, for US shares, indices, currencies and coins. They come from Moomoo when your
  account includes them, and from Yahoo otherwise. Simulated market orders fill at them.
- **Alerts** for a price, a big move in a day, a chart rule such as RSI below 30, news about a company, major news, or
  [important filings](#company-filings) by US companies you hold or watch. They show up as Windows notifications. Alerts never place an order.
- **Watchlist** you fill by searching, or from ready-made lists such as Forex, Crypto and Bursa Malaysia.
- **Markets** with a world map of indices, commodities, currencies, bond yields and coins, maps of the S&P 500 and Bursa Malaysia by
  sector, and the Malaysian and US economy.
- **Swings**, under Markets: industries, shares, currencies, commodities and coins that may move far more than usual in the next five trading days, with the reasons.
  See [how it works](#what-may-swing).
- **Company** pages with revenue, profit, cash, debt, margins and valuation as charts, next to the sector and similar companies.
- **Screener** that finds shares by your own rules, such as low debt and rising profit, or Shariah-compliant shares in a strong trend.
- **Strategies** built from menus, written in Python, or described to the assistant.
- **Company figures in strategies**, such as buying when price to earnings falls below 20. A backtest only sees figures from the day after
  they were published. This works for US companies in the S&P 500.
- **Backtests** with fees and slippage, compared with buying and holding, and with the most recent 30% reported separately
  as unseen data.
- **Simulation accounts** with market, limit and stop orders. A strategy can trade one by itself while the app is open.
- **Ideas and news** from news, science, forum and official feeds, Polymarket odds, and US fund and insider filings. The
  assistant can turn them into trade ideas with evidence, a stop loss and a target. The app then tracks how each one did
  against the US market.
- **News highlights**: a cheap AI model picks the few stories that matter, and a stronger one studies the best for a trade idea. By itself every
  1, 3 or 6 hours if you like, with a notification and a daily spending limit. See [how it works and what it costs](#news-highlights).
- **Notes** on what the news means for each stock or other item: looks good, better avoided, or worth watching. Each note links to
  its stories and shows how the price moved afterwards.
- **Moomoo** accounts, positions and orders. You or the assistant can write an order, and only you can approve it.
- **Place a suggested trade from the chat.** When the assistant suggests a trade, a card under its reply shows the stop loss, the target and a size that
  risks 1% unless you say otherwise. Choose the account, click once to see the final figures and again to place it. Moomoo orders open the usual approval.
- **Options** on US shares and funds: every call and put with its price, a chart of what you could gain or lose, and buying them through
  Moomoo, on its Paper Trading account for options or with real money.
- **Strategies on Moomoo**, on a Paper Trading account or with real money. When a signal comes, Trader writes the order and you approve it, in the app or
  with the button on the notification. A daily loss limit stops them, and **Stop everything** does it at once.
- **Step plans** that build a position in small steps, each approved by you, in simulation or on Moomoo's Paper Trading. See [how they work](#step-plans).
- **Journal** of your finished trades, showing which setups, markets and times of day make or lose you money. See [how it counts](#trading-journal).
- **Portfolio** suggestions at a lower, medium and higher risk, with how much to put in each holding. See [how it works](#portfolio-suggestions).
- **Assistant** that reads prices, marks up the chart, builds and tests strategies, and trades in simulation. Python code
  it writes can't run until you approve it.

Symbols follow Yahoo Finance: `AAPL`, `1155.KL` (Bursa Malaysia), `0700.HK`, `D05.SI`, `BTC-USD`, `MYR=X`. Symbols starting
with `DEMO:` are made-up prices for trying things out offline.

**When Gemini is overloaded** (error 503), another Gemini model on the same key answers, here and in the automatic reviews. Trader never moves to a
more expensive family (Flash can become another Flash or Flash-Lite, but not Pro), although prices differ a little between versions. The chat
says under the reply which model answered, and your next question goes to the model you chose again.

## Step plans

On the Chart page, open **Place order** and choose **Step plan**. Set the budget, the most you can lose, the number of steps and how far apart they are.
Trader shows every step before you start. They work in simulation and on Moomoo's Paper Trading accounts, never with real money.

- **Follow the trend** buys more each time the price has risen by your step, and raises the stop loss. After the last step the stop loss keeps following the price.
- **Buy the dip** buys at most three times as the price falls, with one stop loss below them all that never moves down.
- **You approve every step.** Trader asks while the market is open, and withdraws the question if the price moves away. Skip a step and it asks again after another
  whole step. Saying no to the first one ends the plan.
- **No step is larger than the one before it.** Sizes come from the budget and the most you can lose, fees included. A price that jumps past the stop loss, such as
  overnight, can still cost more.
- **The stop loss** is a normal order in simulation, which fills by itself. Moomoo's Paper Trading doesn't take stop orders, so there Trader watches the price and writes
  a sell order for you to approve, which it can only do while it's running. The same goes for a take profit.
- **Test it first** runs such plans one after another on past prices. It assumes you approve each step at once, and counts the worse order of events within a bar.

## Analyze a chart

Click **Analyze** above the chart. Then ask follow-up questions, or ask for something specific, such as "draw a Fibonacci retracement from the
March low to the June high".

- Trader finds the highs and lows and calculates every line and level itself. The AI only chooses which ones to draw, so its lines sit on real prices.
- It reads the bars you have on screen, from 60 to 400 of them, plus the averages on larger bars.
- It also gets a few [facts about the risk](#background-facts-and-the-record-of-ideas), such as results due within days, and mentions them only when they matter.
- A new analysis replaces the assistant's earlier drawings on that symbol. Yours stay, and so does any of the assistant's that you move or recolour.
  To clear only the assistant's, open the pencil menu.
- Cost: roughly 4 to 9 US cents on Claude Opus 5.6 and half that on Sonnet 5.6. That is an estimate from the size of the request and the prices in December
  2026. The number of tokens used is shown under each reply. Follow-up questions cost more, because they send all of the assistant's tools.
- Levels, trend lines and Fibonacci numbers show where other traders look. They don't predict the price.

## News highlights

Open **Ideas and news, Highlights** and click **Review now**, or choose how often Trader should do it by itself while it's running.

- A cheap model (Claude Haiku 5.5, GPT-6 Luna, Qwen3.8 Flash, or a small Gemini) reads up to 250 new headlines and picks at most six. The model you chose for the assistant then studies
  up to three of those, and ends with a trade idea, a note, or nothing. You can change both models in Settings.
- Trader refuses an idea without a source, a stop loss and a target, one that rests on forum posts alone, and one where the price has already moved half
  of the way to the target or far more than on a normal day. If the market hasn't traded since the news, the idea says so.
- Each study gets [background facts and the record of earlier news ideas](#background-facts-and-the-record-of-ideas).
- Ideas never become orders by themselves. Under **Ideas** you can see how the ones from news reviews did. Judge that record before you
  put real money behind them, because news is often in the price within minutes.
- Cost: roughly 5 to 10 US cents for each story studied on Claude Opus 5.6, about half that on Sonnet 5.6, and under 2 cents for the filter. That is an
  estimate from the size of the requests and the prices in December 2026.
- The daily limit starts at 0.50 US dollars. Trader works out the cost from the tokens used, and stops before a request that could go over. If a model declines
  a request and another one takes over, that one can go slightly over. Set a limit with your AI provider too if you want a guarantee.

## Save notes as a PDF

Open **Ideas and news, Notes** and click **Save as PDF**. Choose all notes, one kind, or tick single investments. Earlier notes are left out unless you switch them on.
The Windows app asks where to save the file and opens it, so you can print it from there. In a browser, the print window opens instead.

## Use ChatGPT

Create a key on [OpenAI's platform](https://platform.openai.com/api-keys) and paste it under **Settings, AI assistant**. A ChatGPT subscription doesn't
include API use, so add credit under Billing there first. Trader starts with GPT-6.2 Sol and filters the news with GPT-6 Luna. You can choose any GPT-5 or
newer model your account has. The token tracker knows the prices of GPT-6.3 Astra, GPT-6.2 Sol, GPT-6.1 Terra and GPT-6 Luna, and assumes a high price for others.
Trader asks OpenAI not to store the conversations for later use through its API.

If OpenAI refuses something because of its usage rules, Trader leaves out the news it had looked up and says so, as it does for Qwen.

## Use Qwen

Trader works with qwen4-max, qwen3.8-max and qwen3.8-flash through Qwen Cloud's pay-as-you-go service in Singapore. Create the key in that region
and paste it under **Settings, AI assistant**. Token Plan keys (they start with `sk-sp-`) are refused, because Qwen doesn't allow them in apps
like this one. The Token Plan's `auto` model isn't offered either. Checking a key sends one tiny question to qwen3.8-flash.

New accounts reportedly get free tokens for each model for 90 days, after which Qwen charges for use. To avoid a bill, switch on **Free quota only** in Qwen Cloud.

Qwen's content filter refuses some requests, sometimes because of an ordinary headline. Trader then leaves out the news results it had just looked up,
answers from the rest, and says so under the reply. In a news review it narrows the refused headlines down to small groups, leaves those out, and shows how many.

## Token tracker

**Settings, Token tracker** shows for each model how many tokens it read and wrote, how long it took, what it cost and how often it failed, in total
and per answer. Choose one kind of work, such as chart analysis, to compare models fairly. It counts from the version that added it. Costs are
estimates from list prices and don't take off free tokens or discounts. If you stop an answer or the connection breaks halfway, its last request isn't counted in full.

## Background facts and the record of ideas

Trader prepares two short summaries for each news study and chart analysis, so the AI reads a few lines instead of looking things up.

- **Background facts** for the symbol: the next results date from Yahoo and, with the Brain connected, the chance of an unusually large move, short interest and
  insider trades. Insider trades come from the SEC's quarterly files, so they can be some months old, and sales planned in advance are left out. Facts that are missing
  or too old are left out.
- They are about risk, **not direction**. In tests none of them told up from down, and the AI is told not to use them that way.
- **The record of earlier ideas**: how many hit the target or the stop, and the average gain for each 1 risked, in total, for that market and that symbol. News studies also see it by
  direction and by how strong the evidence was said to be, and only count ideas from the news.
- Below 30 finished ideas of a kind, the AI is told the record is only a hint. A deleted idea no longer counts, so keep the bad ones too.
- Chart analyses themselves aren't scored yet.

## Company filings

US companies must tell the SEC within days when something important happens. Under **Alerts, New alert, Filings**, Trader can tell you about
results, changes at the top, big deals, new shares for sale and signs of trouble, for all US companies you hold or watch or for one of them.

- Trader looks about every 5 minutes, longer with more than 30 companies, and hourly at night in New York and at weekends. After a gap it
  tells you what it missed in the last 7 days.
- Pay plans, ordinary loans, bond sales and amendments are left out. So are the catch-all parts of a report, "other events" and "Regulation FD",
  where companies put everything from buybacks to slide shows. Simple rules decide this, so now and then one is missed or shown needlessly.
- Companies based outside the US that report on form 6-K, such as TSMC, aren't covered, because that form doesn't say what it's about.
- It needs a contact email, which goes only to sec.gov, and no AI key. Filing alerts never place an order.

## What may swing

Open **Markets, Swings**. A big swing is a five-day move more than twice the usual size for that share, currency or coin.

- The score comes from how much something has swung lately, the VIX fear index, its chart and, for US shares, the coming results day.
- It says how much, **not which way**. In tests on ten years of prices, nothing told up from down better than a coin toss.
- The page shows how the score did on years it hadn't seen, for the group you choose. It works best for shares and least well for coins.
- **What could move it?** has the assistant read the news for what could push it either way. That uses your AI key. How much the news covers a topic isn't part of the score: for oil and
  four currencies, heavy coverage often came before big swings, but the score already caught them. For company shares this is untested.
- A big swing can go against you. Scores never create an idea, an alert or an order.
- It needs the Brain, and is worked out once a night.

## Good to know about company figures

- The market maps, the economy, the screener and company figures in strategies need the Brain, which you connect in Settings.
- US figures come from companies' own filings. For other shares, the Company page shows Yahoo's figures. Those can't be used in backtests,
  because Yahoo doesn't say when each one was published.
- The Brain follows today's S&P 500, so companies that failed or left are missing. Picking a share because it did well and then testing on
  it makes results look better than they would have been.

## Connect Moomoo

1. Open an account in the Moomoo app if you don't have one.
2. In Trader, open **Settings** and click **Download and install OpenD**. Trader gets it from Moomoo's website, checks that Moomoo
   signed it, and opens Moomoo's installer. If you already have the file, choose **Use a file I have**.
3. Log in to OpenD. The first time, Moomoo asks you to complete a questionnaire and agreements.

After that, OpenD opens together with Trader. You can switch that off in Settings. OpenD isn't part of Trader, because we found no
permission from Moomoo to pass it on.

If you run Trader without installing it, download OpenD from Moomoo's website under API, choose the version with a window, and switch
on **Trade through Moomoo** in Settings yourself.

Start with the Moomoo Paper Trading account. To place real orders, switch on **Allow real-money orders** in Settings, then click Unlock in
OpenD and enter your trading password there. This app never asks for that password.

What to expect:

- **This has only been tested against a stand-in for OpenD, not a real Moomoo account.** Check the first few orders in the Moomoo app.
- Moomoo's Paper Trading accounts cover US and Hong Kong shares, take market and limit orders, and don't take stop orders.
- **Moomoo doesn't take real orders for Malaysian shares from other programs**, so Trader blocks them, sales and strategies too, and points you
  to the Moomoo app. Simulation and prices for Malaysian shares work as usual.
- Orders are for shares and funds, market or limit, and good for the day.
- A stop loss goes in as its own order at Moomoo after the whole buy fills. This app must be open at that moment. If it can't be
  placed, the Accounts page says so.
- Moomoo can't link a take profit to a stop loss, so real orders have no take profit.
- An order is sent once. If Moomoo doesn't confirm it, the app looks it up and never sends it again by itself.

### Buy options

Open **Options**, choose a US share, a last day and a contract. Trader shows what you pay, which is also the most you can lose, and what you
could gain or lose at each price of the share.

- Trader buys calls and puts, and sells the ones you hold. It can't sell options you don't have, or combine several into one order.
- Options need their own Moomoo account: the Paper Trading account for options, or a real account that Moomoo approved for them. Real money also needs
  **Allow buying options with real money** in Settings. The largest order you set counts the full cost, 100 shares for each contract.
- Orders are limit orders, good for the day, and each one needs your approval.
- Prices come from Moomoo when your plan includes US options for programs, otherwise from Yahoo Finance, which can be delayed. The expected
  swing, the chance of a profit and the value before the last day are estimates (Black-Scholes, without dividends).
- Trader reminds you from three days before an option you hold ends. An option that is worth something at the end can turn into buying or
  selling 100 shares for each contract, so decide before then.

### Run a strategy on Moomoo

Open a strategy, choose **Run it**, then **Moomoo**. Say which account, how much money it may use, and the bar size (15 minutes or longer).

- When a bar closes with a signal, Trader writes an order and shows a notification with **Approve** and **Dismiss**. Clicking the notification
  itself opens the order. Buys and sells both need your approval, on a Paper Trading account too.
- A buy you don't approve lapses when the next bar closes, or after a day.
- A strategy only sells shares it bought. Shares you bought yourself aren't touched. Strategies that sell short can't run here.
- Signals use Moomoo's price history when your account includes it for programs, and Yahoo's otherwise. The list of strategies shows which one.
  Backtests use Yahoo, so a signal can differ slightly from a test. Moomoo limits how many symbols you can look up in 30 days.
- With real money, the stop loss goes to Moomoo and works by itself. Before a strategy sells, Trader cancels that stop loss, and puts it back if the
  sale doesn't happen. On a Paper Trading account, Trader watches the stop loss and writes a sell order. A take profit is always watched by Trader.
- **Daily loss limit**, RM1,000 unless you change it in Settings: when strategies lose that much since 8 am Malaysian time, before fees, Trader stops
  them and won't buy in that kind of account until the next day. It doesn't sell what they hold.
- **Stop everything**, at the top of the window and in the menu of the icon next to the clock, is for real money only. It stops strategies on the real
  account, withdraws its waiting orders and cancels buys that haven't filled, also those placed in the Moomoo app. Shares and stop losses stay, and
  simulation and Paper Trading keep running.

### Limits for real money

These hold back buys on a real Moomoo account, never sales, Paper Trading or simulation. Change them in Settings, under Moomoo. Trader checks them
when an order is written and again when you approve it.

| Limit | At first | What counts |
| --- | --- | --- |
| Risk per trade | 1% of the account | The loss at the stop loss. For an option, its whole price. |
| In one share | 20% | What you hold, its options, and buys on their way. |
| Open risk | 5% | The loss if every stop loss were hit at once, from today's prices. Shares without a stop loss aren't in it, and Trader says how much that is. |
| Loss in a day | 3% | All trades since 8 am Malaysian time, also those placed in the Moomoo app, before fees, counting what you still hold. |
| Loss in a week | 6% | The same, since Monday, 8 am. |
| Losses in a row | 3 trades | Buying pauses until 8 am the next day. Looks at the last 85 days of orders. |

- A buy without a stop loss needs a typed confirmation.
- Before you approve, Trader warns about results due within 2 days, a price that moved more than 1% since the suggestion, and a possible duplicate.
  Results dates come from Yahoo Finance and can be missing.
- If Moomoo doesn't say what the account is worth, Trader refuses to buy. If it can't work out your losses, it says so and asks for the typed
  confirmation.
- Reaching a loss limit also stops strategies on that account. Nothing is sold, and buys already at Moomoo can still fill.

## Trading journal

Open **Journal** and click **Get my trades from Moomoo**, which needs OpenD, or **Import a file** with the order history you exported as CSV from Moomoo's
desktop app. Using both is fine, because Trader recognises orders it already has. Simulated trades are there by themselves.

- Real money, Moomoo's Paper Trading accounts and simulation are always kept apart.
- A trade runs from the order that opens a position to the one that closes it. Buying and selling in parts counts as one trade, by average cost.
- Results are after fees. Real accounts get their fees from Moomoo, and a file needs its fee columns.
- When you traded in more than one currency, totals are in ringgit at the rate of the day each trade ended.
- Trades of a strategy carry its name as their setup. For your own, click **Edit** and name the setup, using the same words each time.
- Groups with fewer than 10 trades are faded, because luck decides those. "What stands out" lists groups that did better or worse than
  your other trades by more than luck easily explains.
- A sale without a buy on record is left out and listed at the bottom. Import an older file to add the buy.
- An option that ran out counts at what it was worth on its last day, worked out from the share's price.
- **Review my trades** has your AI judge each finished trade as good, mixed or bad, by the decision and not only the result, and write a few lessons. Trader
  measures the chart itself: the trend and the last move when you entered, how far the price went for and against you, and what came after. Each lesson shows
  the trades it rests on, and is marked as an early hint while it could still be luck. Remove a lesson and it won't come back, or add your own.
- Before the assistant suggests a trade, it checks how you did with trades like it, and your lessons. The news review sees the lessons from real money too.
- A review looks at up to 40 new trades at a time and counts towards the daily limit under **Ideas and news, Highlights**. Roughly 5 to 25 US cents on Claude Opus 5.6,
  estimated from the size of the request and the prices in December 2026.
- Orders stay on your computer. If you ask the assistant about your trading, a summary goes to your AI provider.
- **Reading a Moomoo file and history hasn't been tried with a real account yet.** Compare the first totals with the Moomoo app.

## Portfolio suggestions

Open **Portfolio** and enter your savings, when you will need the money and where you want to invest. You get three portfolios with the amount and quantity of each holding.

- **What you own and earn:** tick what applies to you, such as Maybank gold, EPF, fixed deposits, ASB, property, loans, salary or rent, and a box for the amount appears.
  Trader shows everything together, what is left each month and how much of your spending passive income covers. You type the figures in, and they stay on your computer
  unless you ask your AI about them or let them count in a suggestion.
- **Gold in grams** follows the world price in ringgit. Maybank's own price isn't available to Trader, and a bank pays a few percent less when you sell.
- **In a suggestion**, gold and coins you have mean buying less of both. At medium risk, fixed deposits and ASB replace up to half of the bonds, and so does EPF if you need the
  money after 7 years. Fixed deposits and ASB also count towards the six months of spending. Property, shares elsewhere and private retirement schemes don't replace anything
  that is suggested, but your AI knows about them when it chooses. Untick the box in the form to leave all of this out.

- The assistant chooses the holdings and explains them. Trader calculates every amount from real prices, in your own currency. Without an AI key, it uses a
  short list of broad funds, bonds and gold.
- Each risk level has a set mix of bonds, shares, gold and coins. Within each kind, holdings that swing less get more. Past returns are shown, but don't decide the amounts.
- **How much to invest:** if you enter your monthly spending, six months of it stays aside. If you enter the most you could lose in a bad year, Trader suggests an amount
  that should stay within it. A bad year is about one in twenty by the last 5 years' swings, or the worst 12 months since the prices start, whichever is worse. Worse years can come.
- Quantities are whole shares here, and lots of 100 on Bursa Malaysia and in Singapore. Hong Kong lots are assumed, mostly 500 shares, unless Moomoo is connected.
- Nothing is ordered by itself. **Buy** fills in the order form, and **Try it in simulation** buys it all with pretend money.
- Past returns leave out coins, fees and taxes. The US keeps 30% of dividends paid to people in Malaysia, and may tax the estate of someone from abroad who owned more than
  60,000 US dollars of US shares and funds.
- Cost: roughly 10 to 25 US cents on Claude Opus 5.6, estimated from the size of the requests and the prices in December 2026. It counts towards the daily limit under
  **Ideas and news, Highlights**.

## Connect the Brain

The Brain is a separate, private GitHub repository that collects prices, company accounts, economic figures and futures positions every
night. With it, the assistant can compare about 1,700 symbols at once and start from a one-page market brief, which uses few tokens.
Trader works without it.

1. In **Settings**, under **Brain**, follow the link to create a GitHub key.
2. Limit the key to the Brain's repository, with **Contents** set to **Read-only**.
3. Paste the key and click **Check and save key**. The first download is about 60 MB.

The key goes in your computer's keychain and is only sent to GitHub. Trader checks for new data every hour while it's open. If GitHub can't
be reached or the key expires, the last copy keeps working.

## Good to know

- Prices come from Yahoo Finance through an unofficial library. They can be delayed, wrong or briefly unavailable, and are
  for personal use.
- The **Live** dot shows that a price is streaming. Some exchanges, such as Hong Kong and Malaysia, only send free prices about 15 minutes late or
  not at all. The history on charts and in backtests always comes from Yahoo.
- Alerts pause when you quit Trader or the computer sleeps. A price alert then looks back at what it missed. "Major news" means that at least three
  outlets report the same story, the US central bank publishes a decision, or betting odds jump by 20 points.
- News loads when you open the page or ask the assistant, at most every 15 minutes. You can add any RSS feed under
  **Ideas and news, News, Sources**. The assistant can't open Google News links or stories behind a paywall, so it only sees
  those headlines.
- The US regulator asks for a contact email before it shares filings. The app stores yours on your computer and sends it only to
  sec.gov.
- Ideas are the AI's opinion, drawn from sources that can be wrong or misleading. Give the track record time before you trust it.
- Backtests are estimates. Orders are assumed to fill in full, dividends are folded into past prices, and stocks that no
  longer trade are missing. A good past result doesn't mean a good future one.
- Simulation accounts, backtests and simulated step plans buy **parts of US shares**, as the Moomoo app does: from 0.0001 share, for at least US$5. A buy of less
  than one share costs 0.99% of its value where that is less than the account's fee per order. Short sales, Portfolio's amounts, other markets, and every
  order Trader sends to Moomoo stay in whole shares, so a backtest with little money can do better or worse than the same strategy on a Moomoo account. The
  Moomoo app offers parts of some US shares only, and has its own rules for these orders. Check there before you copy a trade.
- Hong Kong lot sizes differ by company and aren't checked, so round those orders yourself.
- Python strategies are kept from using files, the internet and other programs, but that isn't a full safeguard. Only run code you
  have read.
- Your accounts, strategies and chats stay on your computer, in `%APPDATA%\Trader\data`, or in the `data` folder if you use `run.py`.
  Uninstalling Trader leaves them there. API keys go in your computer's keychain, or in a private file
  in that folder if there isn't one. When you use the assistant, your messages and what it looks up go to the provider you chose.
- This is a tool, not financial advice.

## For developers

```bash
.venv/bin/pip install pytest httpx && .venv/bin/python -m pytest
```

```bash
cd web && npm install && npm run build
```

The built page is committed in `trader/static` so that running the app needs only Python.

The desktop app is in `desktop`. It is an Electron window around the same server. After `python run.py` has run once:

```bash
cd desktop && npm install && npm start
```

GitHub builds and tests the Windows installer for every pull request. Every change merged into the default branch becomes a new release,
which installed copies then offer as an update.
