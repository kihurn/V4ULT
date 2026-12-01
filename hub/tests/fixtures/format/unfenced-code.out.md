# ML Snippets

## Scikit-learn code
- .fit means learn from the data.

from sklearn.linear_model import LinearRegression
reg = LinearRegression()
reg.fit(X, y)

# predict
predictions = reg.predict(X)

## Regularization
- Total Cost = Loss function + penalty
- **L1**, the sum of absolute weights
