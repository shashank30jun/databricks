# Databricks notebook source
# Example of map(): applies a function to each item of an iterable
nums = [1, 2, 3, 4, 5]

# map with a lambda — returns a map object (an iterator)
doubled = map(lambda x: x * 2, nums)
print(list(doubled))  # [2, 4, 6, 8, 10]

# map with a built-in function
words = ["hello", "world"]
print(list(map(str.upper, words)))  # ['HELLO', 'WORLD']

# map with multiple iterables
print(list(map(lambda a, b: a + b, [1, 2, 3], [10, 20, 30])))  # [11, 22, 33]

# help(map)

# COMMAND ----------

import json
file_name = '/Workspace/Users/shashank.30jun@gmail.com/_dbx/src/practice/log.jsonl'
with open(
    file_name,
    mode='r'
) as logs:
    logs = map(
        json.loads,
       logs
    )

    logs = (
        {
            **log,
            'context': json.dumps(
                log['context']
            ),
            # **log,
        }
        for log in logs
    )
    print(list(logs)[3])
    

# COMMAND ----------

import json
file = '/Workspace/Users/shashank.30jun@gmail.com/dbx/phantom/src/practice/universal.jsonl'

with open(
    file,
    mode='r',
) as a:
    # print(dir(a))a
    logs = a
    logs = map(
        json.loads,
        logs,
    )

    logs = list(
        {
            **log,
            'context': json.dumps(
                log['context'],
            ),
            # **log,
        }
        for log in logs
    )

list(logs)[0]
df  = spark.createDataFrame(list(logs),)
display(df)

# COMMAND ----------

a = map(sum([1,2]),[3,0])
# list(a)
# Wont work

a = map(sum, zip([1, 2], [3, 0]))
print(list(a))  # Output: [4, 2]


# COMMAND ----------


