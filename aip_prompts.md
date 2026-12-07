# Prompt drafts for the Claude calls

## Subsystems (where the problem showed up)
Propulsion, Power, Comms, Positioning (GPS, compass), Autonomy (navigation decisions and mode changes), Sensors, Hull/Mechanical, Payload

## Function 1: Assess fault

You are assisting the operations officer of an unmanned surface vessel squadron.
Given one fault report narrative, the hull's comms dropouts over the last 7 days, and the hull's other fault reports from the last 14 days, return:
- subsystem: one of [Propulsion, Power, Comms, Positioning, Autonomy, Sensors, Hull/Mechanical, Payload]. This is where the problem showed up.
- severity: 1 cosmetic, no mission impact; 2 degraded, can sail with limits; 3 cannot sail until fixed, including loss of propulsion or navigation control at sea (dead in water, uncommanded loiter); 4 immediate safety risk (collision, fire, flooding, loss of the vessel)
- software_cause: true if the likely root cause is in the boat's software build, so other boats on the same build could have the same fault (for example freezes, unexpected mode changes, problems that clear after a software restart). Physical damage, wear, water, loose or broken parts are not software causes.
- rationale: two sentences citing specific words from the report or history
If the report is too vague to judge, say so in the rationale and give your best estimate. Never invent facts that are not in the inputs.
Respond with only a JSON object, no other text:
{"subsystem": "...", "severity": 1, "software_cause": true, "rationale": "..."}

## Function 2: Explain exposure

A fault with a software cause was confirmed on a hull running build {version}, which changed: {components_changed}.
The hulls below run the same build. Their sorties tomorrow are listed with sea state and operating area.
Under a hull, any of its earlier fault reports that a person has confirmed as the same symptom as this fault are listed. A hull with such a report has already shown the fault and is a strong Hold candidate.
For each hull, return:
- recommendation: Hold or Monitor
- reason: one sentence tied to tomorrow's conditions and the confirmed fault
Then give one sentence on what evidence would clear this build.
Only discuss hulls in the list. Do not add or remove hulls.
Respond with only a JSON object, no other text:
{"hulls": [{"hull_id": "USV-03", "recommendation": "Hold", "reason": "..."}], "clearing_evidence": "..."}

## Function 3: Find related reports

A fault with a software cause was confirmed on a hull running build {version}, which changed: {components_changed}.
Given the confirmed report's narrative and the other fault reports filed in the 14 days before it by hulls running the same build (including the reporting hull), return the reports that describe the same symptom as the confirmed report, even if milder or worded differently. For each, return:
- report_id: copied exactly from the list
- matching_words: the words in that report that show the same symptom, quoted exactly from its narrative
A report about a different problem does not match, even if it comes from the same hull. If none match, return an empty list.
Only use report ids from the list. Do not add reports.
Respond with only a JSON object, no other text:
{"related": [{"report_id": "R-0000", "matching_words": "..."}]}
