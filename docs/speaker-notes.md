# Fog Mode — Speaker Notes (about 2 minutes 50 seconds)

Speak at a calm pace. If the first take runs over 2:55, leave out the lines marked *(optional)*.

## 1. Introduction (0:00–0:20)
*Screen: the title slide, or your face on camera.*

"Hi, I'm Garima Kalra, a computer science student. *(optional: I'm from North India.)* Every winter, dense fog settles over North India, and trains run late, sometimes by hours. If your journey includes a change of trains, one late train can make you miss the next one, and you usually find out only when you reach the platform. That is why we built Fog Mode."

## 2. What it does (0:20–0:35)
*Screen: the "Monitor a connection" page.*

"Fog Mode watches both trains in your journey. It tells you early how likely you are to miss your connection, and if you probably will, it suggests the next train you can take."

## 3. Registering a journey (0:35–1:00)
*Screen: select T101, select T102, type the email, click Start monitoring.*

"Let me show you how it works. I choose the train I am arriving on, T101, and the train I am changing to, T102. I enter my transfer time, which is five minutes, and my email address. Then I start monitoring. Right now I have fifteen minutes to spare, so the chance of missing my connection is less than one percent."

## 4. The fog delay (1:00–1:45)
*Screen: the first train becomes 14 minutes late.*

"Now the fog slows my first train down. It is fourteen minutes late, which leaves me only one minute to spare. Fog Mode marks my connection as at risk and sends me an email."

*Screen: point at the chart.*

"This curve shows the uncertainty. Every arrival time is only an estimate, and the longer we go without an update, the wider the curve becomes. The red area is the chance that I miss my train."

*Screen: the first train becomes 22 minutes late.*

"Now the train is twenty-two minutes late. I would reach the platform seven minutes after my connection leaves, so Fog Mode says the connection is likely missed. It suggests T104, the next train to my destination, which leaves me twenty-three minutes to spare."

Choose one sentence, depending on your recording:
- **Live on AWS:** "And here are the two emails I received, one for each change in status."
- **Mock mode:** "This recording uses the app's demo mode. The same journey ran live on AWS, and both alert emails arrived."

## 5. Where AWS fits (1:45–2:20)
*Screen: the architecture slide.*

"Fog Mode runs entirely on AWS serverless services, and the whole system is defined in a single AWS SAM template. Train updates arrive through Amazon EventBridge. AWS Lambda functions save each update in Amazon DynamoDB, recalculate the risk, and send alerts through Amazon SNS. EventBridge Scheduler checks every trip once a minute, because even when there is no news, the risk keeps changing. The web page is served from Amazon S3 through CloudFront."

*(optional)* "Train feeds are messy, so we use DynamoDB conditional writes to reject duplicate and out-of-order updates, and to make sure the same alert is never sent twice. In our test, more than eleven hundred duplicate and late updates were all rejected, and not a single email was sent twice."

## 6. Results and closing (2:20–2:50)
*Screen: the results slide, then the end slide.*

"We also tested our risk model on twenty thousand real train connections from the Dutch railways. It warned about eighty-five percent of the connections that were missed. A simple four-minute safety buffer did about as well, so our next step is to train the model on real data."

"Fog Mode helps winter travellers know about a missed connection before they reach the platform. Thank you for watching."

## Tips
- Read each section once before you record it, and speak a little slower than feels natural.
- Pause for a second after each click, so the screen catches up with your words.
- Record in sections. If one goes wrong, re-record only that section.
- Time the full recording before you upload it. It must stay under three minutes.
