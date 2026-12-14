"""How each pair of types works together: one line per pair, 120 in all, plus one for two of a kind.

{A} is the first type in the key and {B} the second. Whichever one the reader is becomes "you", the other "they";
the two share verb forms, so one line reads correctly from both sides. Lower case {a} {b} inside a sentence,
{As} {as} {Bs} {bs} for your/their, {Ao} {Bo} for you/them. Never put a verb form that only fits one of them.
"""

PAIRS = {
    # Air-Traffic Controller: many sessions, keeps adding, lets it run, replies fast
    "HBAF HBAD": "You both open ten fronts before lunch. {B} want to read what came back. {A} already told it to ship.",
    "HBAF HSAF": "Volume is not the problem. {B} hand out clean little jobs, {a} keep adding to them, and neither of you checks the pile.",
    "HBAF HSAD": "{A} fill the queue faster than {b} can read it. The merge button belongs with {Bo}.",
    "HBAF HBCF": "Between you, every idea gets started today. {A} walk away from it, {b} keep poking it, and finishing it is nobody’s job.",
    "HBAF HBCD": "{A} say go before {b} have found the right file. {Bs} map is better. {As} map is already in production.",
    "HBAF HSCF": "Two people answering at full speed. {B} catch the wrong turns {a} wave through.",
    "HBAF HSCD": "{B} keep the queues tidy. {A} keep throwing things into them. It works for about a week.",
    "HBAF VSAD": "{A} start everything and {b} read everything. Most good teams run like this without admitting it.",
    "HBAF VSAF": "Nobody here reads the output. It will be the fastest week of your lives, followed by a long weekend.",
    "HBAF VBAF": "{A} flood ten sessions, {b} flood one. You would get on well and have no idea what shipped.",
    "HBAF VBAD": "{B} write one careful page before anything moves. {A} have nine things moving by then.",
    "HBAF VSCF": "{B} want to stamp every change, and {a} send forty an hour. Somebody is going to need a second stamp.",
    "HBAF VSCD": "{A} measure the day in things started, {b} in things finished. Swap notes on Friday and you both look good.",
    "HBAF VBCD": "{A} skim ten problems while {b} live inside one. {B} know why it broke. {A} know what else did.",
    "HBAF VBCF": "{B} steer one bike. {A} launch ten and let go of the handlebars.",
    # Chaos Admiral: many sessions, keeps adding, lets it run, reads first
    "HBAD HSAF": "Two fleets. {A} overload every boat and inspect the wrecks. {B} send each out with one parcel and never look back.",
    "HBAD HSAD": "You both let agents run and read the results. {B} gave each one a single job, so {bs} reading is shorter.",
    "HBAD HBCF": "{A} launch it and leave. {B} launch it and keep leaning over the rail with one more idea.",
    "HBAD HBCD": "Two explorers and no base camp. You will both find remarkable things and neither of you will remember where.",
    "HBAD HSCF": "{B} correct course every minute. {A} check at sunset whether the ship is still floating.",
    "HBAD HSCD": "{A} bring the bold bet. {B} bring the checklist that should have come first.",
    "HBAD VSAD": "You both read at the end. {B} have one thing to read. {A} have eleven.",
    "HBAD VSAF": "{B} said yes without looking. {A} look three days later and find out what you both agreed to.",
    "HBAD VBAF": "Both of you overload the agent. {A} spread the weight around, {b} find out how much one can carry.",
    "HBAD VBAD": "{B} plan one expedition properly. {A} send five and see which come back. Fund both.",
    "HBAD VSCF": "{A} leave a whole fleet unattended. {B} would like to see each captain’s papers first.",
    "HBAD VSCD": "{A} launch, {b} land. Nothing crashes, and something does leave the ground.",
    "HBAD VBCD": "{A} cover the whole sea. {B} go to the bottom of one part of it. You will meet at a wreck.",
    "HBAD VBCF": "{B} touch the wheel every few seconds. {A} are below deck, trusting the wind.",
    # Parallel Sniper: many sessions, one job each, lets it run, replies fast
    "HSAF HSAD": "Identical until the end, when {b} read the result and {a} are already aiming at the next one.",
    "HSAF HBCF": "{A} call it done. {B} remember one more thing it could do.",
    "HSAF HBCD": "{A} know exactly which line to change. {B} would like a tour of the building first.",
    "HSAF HSCF": "Small jobs, quick replies, a lot of windows. {B} hover and {a} don’t. You could share a keyboard.",
    "HSAF HSCD": "{A} take the shot, {b} walk over and check the target. A good pair, if {b} can keep up.",
    "HSAF VSAD": "{A} do twenty small things while {b} do one large one. Stand-up will confuse both of you.",
    "HSAF VSAF": "The same trigger finger. {A} just have more targets. Please let somebody else read the diff.",
    "HSAF VBAF": "{A} give ten agents one job each. {B} give one agent all ten. Compare bills at the end of the month.",
    "HSAF VBAD": "{B} are on page four of the brief. {A} already fixed what was on page one.",
    "HSAF VSCF": "{A} bring the volume, {b} bring the stamp. The line outside {bs} door gets long, and it is worth it.",
    "HSAF VSCD": "{B} polish one thing until it shines. {A} ship thirty that mostly work. Which is better changes weekly.",
    "HSAF VBCD": "{A} hit what shows on the surface. {B} know what it is attached to.",
    "HSAF VBCF": "{A} fire and forget. {B} fire, then run alongside the bullet giving it directions.",
    # Async Architect: many sessions, one job each, lets it run, reads first
    "HSAD HBCF": "{A} draw a plan with one job per box. {B} write in the margins until there are no margins.",
    "HSAD HBCD": "You both read everything. {A} know what {a} are looking for. {B} are enjoying the view.",
    "HSAD HSCF": "{B} want an answer within the minute. {A} are still reading the last one. Expect a lot of “any update?”",
    "HSAD HSCD": "Nearly twins. {A} check at the end, {b} check on the way. Your code reviews will be polite and endless.",
    "HSAD VSAD": "The same good habits in different quantities: {a} run six clean jobs, {b} run one. Very little drama.",
    "HSAD VSAF": "{B} say done. {A} ask what done means. You need each other more than either will admit.",
    "HSAD VBAF": "{A} would split it into nine tickets. {B} already pasted all nine into one message.",
    "HSAD VBAD": "Two planners. {A} write nine short briefs and {b} write one long one. A calm, slightly smug team.",
    "HSAD VSCF": "{A} leave the agents alone overnight. {B} would set an alarm to approve something at 3 a.m.",
    "HSAD VSCD": "Careful and more careful. {A} move a whole row of things slowly, {b} move one. All of it will be correct.",
    "HSAD VBCD": "{A} stay above it and see how the parts fit. {B} climb in and find the part that doesn’t.",
    "HSAD VBCF": "{A} plan the route, {b} ride it. The plan survives about two turns, which is more than usual.",
    # Side-Quest Giver: many sessions, keeps adding, short leash, replies fast
    "HBCF HBCD": "A hundred open tabs between you. {B} are reading them. {A} are adding to them.",
    "HBCF HSCF": "Fast talkers, both of you. {B} stick to the subject. {A} change it.",
    "HBCF HSCD": "{B} sort the pile into neat queues. {A} put a “btw” on top of each one.",
    "HBCF VSAD": "{B} set one long run going and leave it alone. {A} would have interrupted it four times by now.",
    "HBCF VSAF": "{B} say yes to whatever comes back. {A} say “yes, and”.",
    "HBCF VBAF": "Neither of you has ever finished a list. {A} spread it over six windows, {b} pour it into one.",
    "HBCF VBAD": "{B} think for an hour and send one message. {A} send it in eleven parts, two of them about something else.",
    "HBCF VSCF": "{B} stamp one thing at a time. {A} slide four more under the stamp.",
    "HBCF VSCD": "{B} have one clean desk. {A} keep leaving things on it.",
    "HBCF VBCD": "{A} find the side quests, {b} finish the main one. Somehow the game gets completed.",
    "HBCF VBCF": "Both of you steer by adding things. {B} at least stay in one room.",
    # Context Tourist: many sessions, keeps adding, short leash, reads first
    "HBCD HSCF": "{A} are still looking at the map. {B} asked for directions six times and have arrived.",
    "HBCD HSCD": "You both read every word. {B} file it. {A} wander off with it.",
    "HBCD VSAD": "{A} know a little about every folder, {b} know everything about one. Together that is almost documentation.",
    "HBCD VSAF": "{B} ship it in one word. {A} find out what it touched.",
    "HBCD VBAF": "{B} pour everything in. {A} want to know where each thing came from. Half of it turns out to be archaeology.",
    "HBCD VBAD": "{B} set a direction and leave. {A} take the scenic route and come back with a different destination.",
    "HBCD VSCF": "{A} bring back five findings. {B} will look at them one at a time, thank you.",
    "HBCD VSCD": "{A} notice everything that is broken in the house. {B} fix one hinge, properly. Keep a list between you.",
    "HBCD VBCD": "{A} visit every city, {b} move to one. You both come home knowing more than the job needed.",
    "HBCD VBCF": "{B} are three turns ahead before {a} finish reading the sign.",
    # Ping-Pong Shipper: many sessions, one job each, short leash, replies fast
    "HSCF HSCD": "The same table. {A} return the ball at once. {B} examine it first.",
    "HSCF VSAD": "{B} want forty quiet minutes. {A} sent nine messages in them.",
    "HSCF VSAF": "{A} check in just often enough to catch what {b} nod through. The meetings are very short.",
    "HSCF VBAF": "{B} say it all at once, {a} say it in rallies. The agent would be grateful for an average.",
    "HSCF VBAD": "{B} write the whole plan up front and {a} heckle it into shape. Good plans come out of this.",
    "HSCF VSCF": "Short leashes everywhere. {B} hold one, {a} hold eight, and no agent here has ever been lonely.",
    "HSCF VSCD": "{A} reply before {b} reach the end of the paragraph. The important part was at the end of the paragraph.",
    "HSCF VBCD": "{B} are forty minutes down. {A} keep tapping on the glass.",
    "HSCF VBCF": "Pure conversation. {A} keep many going, {b} keep one. On a call together, nothing else would happen that day.",
    # Queue Juggler: many sessions, one job each, short leash, reads first
    "HSCD VSAD": "{A} read as it goes, {b} read when it lands. Between you, nothing slips except the date.",
    "HSCD VSAF": "{B} shipped it while {a} were on line twelve. Line thirteen was the interesting one.",
    "HSCD VBAF": "{B} pour, {a} sort. {B} think it happens by itself.",
    "HSCD VBAD": "{B} want one big delivery, {a} want five small ones. Either way, somebody will read what arrives.",
    "HSCD VSCF": "Two gatekeepers. {B} have one gate and quick reflexes. {A} have five gates and a clipboard.",
    "HSCD VSCD": "The tidiest pair here. {A} keep five things in order, {b} keep one perfect. Invite somebody who breaks things.",
    "HSCD VBCD": "{B} lose the whole afternoon to one problem. {A} lose a little of it to every problem.",
    "HSCD VBCF": "{B} change direction mid-sentence. {A} had already filed the sentence.",
    # Systems Conductor: one session, one job, lets it run, reads first
    "VSAD VSAF": "One clean job each, left alone to finish. Then {a} open the diff and {b} close the laptop.",
    "VSAD VBAF": "{A} conduct one piece at a time. {B} hand the orchestra every score at once.",
    "VSAD VBAD": "Patient people. {B} put everything in the brief, {a} put one thing in it, and you both wait. Bring a book.",
    "VSAD VSCF": "{A} let it play to the end. {B} stop it every eight bars to ask how it is going.",
    "VSAD VSCD": "Both of you finish things. {B} watch every step, {a} trust the run. It is a very quiet argument.",
    "VSAD VBCD": "{A} leave the problem to run, {b} get in with it. You would write an excellent postmortem together.",
    "VSAD VBCF": "{B} and the agent talk constantly. {A} said one thing at nine and will speak again at noon.",
    # Ghost Shipper: one session, one job, lets it run, replies fast
    "VSAF VBAF": "Two people who say go. {A} meant one thing by it. {B} meant eleven.",
    "VSAF VBAD": "{B} wrote two thousand words. {A} wrote “ship it”. The results were about the same, which annoys one of you.",
    "VSAF VSCF": "{A} press the button, {b} stand next to it. Nothing bad has reached a customer since.",
    "VSAF VSCD": "{B} take every step carefully. {A} skip to the end and ask how it went.",
    "VSAF VBCD": "{A} leave no trace, {b} leave four hundred messages. Only {b} could write the changelog.",
    "VSAF VBCF": "{B} narrate the whole ride. {A} get out at the first stop without saying goodbye.",
    # Firehose Delegator: one session, keeps adding, lets it run, replies fast
    "VBAF VBAD": "You both send everything in one go. {B} arranged it into sections first.",
    "VBAF VSCF": "{B} accept one item per visit. {A} arrive with a truck.",
    "VBAF VSCD": "{A} send twelve asks and forget seven of them. {B} would have noticed by the second.",
    "VBAF VBCD": "The same packed session. {A} say go and look away. {B} read on until ask number five turns up.",
    "VBAF VBCF": "One overloaded car, two drivers. {B} keep a hand on the wheel. {A} keep adding luggage.",
    # Spec Monk: one session, keeps adding, lets it run, reads first
    "VBAD VSCF": "{A} would like to be left alone with the plan. {B} would like to approve its title.",
    "VBAD VSCD": "{A} think it through before, {b} think it through during. The first draft stands no chance.",
    "VBAD VBCD": "{A} draw the map and {b} go in to check it. The map gets longer, and so does the trip.",
    "VBAD VBCF": "{A} settled it on Monday. {B} have reopened it at every corner since.",
    # The Gatekeeper: one session, one job, short leash, replies fast
    "VSCF VSCD": "One thing at a time, supervised. {A} decide in a second, {b} in a page. {B} are usually right. {A} are usually home by six.",
    "VSCF VBCD": "{A} check the surface quickly, {b} check the foundations slowly. It will be safe, and somewhat late.",
    "VSCF VBCF": "Neither of you can let go of the agent. {B} keep adding stops. {A} keep checking tickets.",
    # Clean Operator, Deep Diver, Tandem Racer
    "VSCD VBCD": "You both read every step. {A} stop when it is done. {B} stop when it is understood.",
    "VSCD VBCF": "{A} like a straight road. {B} treat the road as a suggestion.",
    "VBCD VBCF": "The same long conversation. {A} think and then answer. {B} answer and think on the way.",
}

SELF = {
    "HBAF": "Two of you in one repo would need a second airport.",
    "HBAD": "Two of you would sink something and write a thorough report about it.",
    "HSAF": "Two of you would empty the backlog, and nobody would know what had been in it.",
    "HSAD": "Two of you would get on perfectly, by comment, two days apart.",
    "HBCF": "Two of you would never run out of things to start.",
    "HBCD": "Two of you would know where everything is and have moved none of it.",
    "HSCF": "Two of you would answer each other before the question ended.",
    "HSCD": "Two of you would sort the work beautifully, and then sort it again.",
    "VSAD": "Two of you would ship twice a week, without a word, and it would work.",
    "VSAF": "Two of you would ship it before anyone found out.",
    "VBAF": "Two of you would fill the context window by ten in the morning.",
    "VBAD": "Two of you would write a superb document about how to begin.",
    "VSCF": "Two of you would each be waiting for the other’s approval.",
    "VSCD": "Two of you would make one flawless thing.",
    "VBCD": "Two of you would go under together and have to be called for dinner.",
    "VBCF": "Two of you would fight over the handlebars and still arrive first.",
}


def _plural(name):
    return (name[4:] if name.startswith("The ") else name) + "s"


def pair_line_for_card(mine, theirs, names):
    """The pair's line for a shared image, which both people read: type names in the plural instead of you and they.

    Plural names take the same verb forms as "you" and "they", so every line stays grammatical. `names` maps a code to
    its type name.
    """
    if mine == theirs:
        return SELF[mine]
    key = f"{mine} {theirs}"
    first, second = (mine, theirs) if key in PAIRS else (theirs, mine)
    text = PAIRS[f"{first} {second}"]
    for letter, code in (("a", first), ("b", second)):
        plural = _plural(names[code])
        for case, word in (("", plural), ("s", plural + "’"), ("o", plural)):
            text = text.replace("{" + letter.upper() + case + "}", word).replace("{" + letter + case + "}", word)
    return text


def pair_line(mine, theirs):
    """How the reader (type code `mine`) works with a `theirs`, or with another of their own kind."""
    if mine == theirs:
        return SELF[mine]
    key = f"{mine} {theirs}"
    me_first = key in PAIRS
    text = PAIRS[key if me_first else f"{theirs} {mine}"]
    you = {"": "You", "s": "Your", "o": "You"}
    they = {"": "They", "s": "Their", "o": "Them"}
    for letter, words in (("a", you if me_first else they), ("b", they if me_first else you)):
        for case, word in words.items():
            text = text.replace("{" + letter.upper() + case + "}", word if case != "o" else word.lower())
            text = text.replace("{" + letter + case + "}", word.lower())
    return text
