# DL lecture 4 notes

## Gradient descent
- updates the weights step by step to reduce the loss
  - learning rate too big and it overshoots
  - learning rate too small and training is very slow

## Backprop
- uses the chain rule to push the error back through the layers

## To do
- [ ] revise the chain rule before the midterm
- [ ] ask prof about the tutorial 3 question on batch norm

## Overfitting
- model memorises the training data
- dropout randomly switches off neurons while training
- early stopping, stop when the validation loss rises
