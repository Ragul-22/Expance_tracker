from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
from models import db, User, Expense, Category, Budget
import matplotlib
matplotlib.use('Agg')  # Set the backend to Agg before importing pyplot
import matplotlib.pyplot as plt
from io import BytesIO
import base64
from datetime import datetime, timedelta, date
import pandas as pd
from sqlalchemy.exc import IntegrityError

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

@app.context_processor
def inject_now():
    return {'now': datetime.now()}

with app.app_context():
    db.create_all()

@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    recent_expenses = Expense.query.filter_by(user_id=user_id).order_by(Expense.date.desc()).limit(5).all()
    
    categories = Category.query.filter_by(user_id=user_id).all()
    category_data = []
    for category in categories:
        total = sum(exp.amount for exp in category.expenses)
        if total > 0:
            category_data.append({
                'name': category.name,
                'total': total
            })
    
    budgets = Budget.query.filter_by(user_id=user_id).all()
    budget_data = []
    for budget in budgets:
        category_expenses = sum(exp.amount for exp in budget.category.expenses)
        percentage = (category_expenses / budget.amount) * 100 if budget.amount > 0 else 0
        budget_data.append({
            'category': budget.category.name,
            'budget': budget.amount,
            'spent': category_expenses,
            'percentage': min(percentage, 100)
        })
    
    trend_img = generate_spending_trend(user_id)
    
    return render_template('index.html', 
                         recent_expenses=recent_expenses,
                         category_data=category_data,
                         budget_data=budget_data,
                         trend_img=trend_img)

def generate_spending_trend(user_id):
    end_date = date.today()
    start_date = end_date - timedelta(days=30)
    
    expenses = Expense.query.filter(
        Expense.user_id == user_id,
        Expense.date >= start_date,
        Expense.date <= end_date
    ).all()
    
    if expenses:
        dates = [exp.date for exp in expenses]
        amounts = [exp.amount for exp in expenses]
        
        df = pd.DataFrame({'date': dates, 'amount': amounts})
        df['date'] = pd.to_datetime(df['date'])  # Ensure date is datetime type
        daily_spending = df.groupby('date')['amount'].sum()
        
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.plot(daily_spending.index, daily_spending.values, marker='o', color='#4e73df')
        ax.set_title('30-Day Spending Trend', pad=20)
        ax.set_xlabel('Date')
        ax.set_ylabel('Amount (₹)')
        ax.grid(True, linestyle='--', alpha=0.7)
        plt.tight_layout()
        
        img = BytesIO()
        plt.savefig(img, format='png', dpi=100, transparent=True)
        img.seek(0)
        plt.close(fig)
        
        return base64.b64encode(img.getvalue()).decode('utf-8')
    return None

@app.route('/add_expense', methods=['GET', 'POST'])
def add_expense():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    categories = Category.query.filter_by(user_id=user_id).order_by(Category.name).all()
    
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
            description = request.form['description'].strip()
            category_id = int(request.form['category'])
            expense_date = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
            
            if amount <= 0:
                flash('Amount must be greater than zero!', 'danger')
            elif not description:
                flash('Description cannot be empty!', 'danger')
            else:
                new_expense = Expense(
                    amount=amount,
                    description=description,
                    category_id=category_id,
                    user_id=user_id,
                    date=expense_date
                )
                
                db.session.add(new_expense)
                db.session.commit()
                
                flash('Expense added successfully!', 'success')
                return redirect(url_for('index'))
        
        except ValueError:
            flash('Invalid input data! Please check your entries.', 'danger')
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'danger')
    
    return render_template('add_expense.html', 
                         categories=categories,
                         default_date=date.today().strftime('%Y-%m-%d'))

@app.route('/expenses')
def view_expenses():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    category_id = request.args.get('category')
    
    query = Expense.query.filter_by(user_id=user_id)
    
    if start_date:
        start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
        query = query.filter(Expense.date >= start_date)
    
    if end_date:
        end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
        query = query.filter(Expense.date <= end_date)
    
    if category_id:
        query = query.filter(Expense.category_id == category_id)
    
    expenses = query.order_by(Expense.date.desc()).all()
    categories = Category.query.filter_by(user_id=user_id).order_by(Category.name).all()
    
    return render_template('expenses.html', 
                         expenses=expenses,
                         categories=categories,
                         start_date=start_date.strftime('%Y-%m-%d') if start_date else '',
                         end_date=end_date.strftime('%Y-%m-%d') if end_date else '',
                         selected_category=int(category_id) if category_id else '')

@app.route('/delete_expense/<int:expense_id>', methods=['POST'])
def delete_expense(expense_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    expense = Expense.query.get_or_404(expense_id)
    
    if expense.user_id != session['user_id']:
        flash('You are not authorized to delete this expense!', 'danger')
        return redirect(url_for('view_expenses'))
    
    db.session.delete(expense)
    db.session.commit()
    
    flash('Expense deleted successfully!', 'success')
    return redirect(url_for('view_expenses'))

@app.route('/budgets', methods=['GET', 'POST'])
def manage_budgets():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    categories = Category.query.filter_by(user_id=user_id).order_by(Category.name).all()
    budgets = Budget.query.filter_by(user_id=user_id).all()
    
    if request.method == 'POST':
        try:
            category_id = int(request.form['category'])
            amount = float(request.form['amount'])
            
            if amount <= 0:
                flash('Budget amount must be greater than zero!', 'danger')
            else:
                existing_budget = Budget.query.filter_by(
                    category_id=category_id,
                    user_id=user_id
                ).first()
                
                if existing_budget:
                    existing_budget.amount = amount
                    flash('Budget updated successfully!', 'success')
                else:
                    new_budget = Budget(
                        category_id=category_id,
                        amount=amount,
                        user_id=user_id
                    )
                    db.session.add(new_budget)
                    flash('Budget created successfully!', 'success')
                
                db.session.commit()
        
        except ValueError:
            flash('Invalid input data! Please check your entries.', 'danger')
        except Exception as e:
            db.session.rollback()
            flash('An error occurred while saving the budget.', 'danger')
        
        return redirect(url_for('manage_budgets'))
    
    return render_template('budgets.html', 
                         categories=categories,
                         budgets=budgets)

@app.route('/delete_budget/<int:budget_id>', methods=['POST'])
def delete_budget(budget_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    budget = Budget.query.get_or_404(budget_id)
    
    if budget.user_id != session['user_id']:
        flash('You are not authorized to delete this budget!', 'danger')
        return redirect(url_for('manage_budgets'))
    
    db.session.delete(budget)
    db.session.commit()
    
    flash('Budget deleted successfully!', 'success')
    return redirect(url_for('manage_budgets'))

@app.route('/categories', methods=['GET', 'POST'])
def manage_categories():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    
    if request.method == 'POST':
        name = request.form['name'].strip()
        
        if not name:
            flash('Category name cannot be empty!', 'danger')
        elif len(name) > 50:
            flash('Category name is too long (max 50 characters)!', 'danger')
        else:
            try:
                new_category = Category(name=name, user_id=user_id)
                db.session.add(new_category)
                db.session.commit()
                flash('Category added successfully!', 'success')
            except IntegrityError:
                db.session.rollback()
                flash('Category already exists!', 'danger')
            except Exception as e:
                db.session.rollback()
                flash('An error occurred while adding the category.', 'danger')
        
        return redirect(url_for('manage_categories'))
    
    categories = Category.query.filter_by(user_id=user_id).order_by(Category.name).all()
    return render_template('categories.html', categories=categories)

@app.route('/delete_category/<int:category_id>', methods=['POST'])
def delete_category(category_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    category = Category.query.get_or_404(category_id)
    
    if category.user_id != session['user_id']:
        flash('You are not authorized to delete this category!', 'danger')
        return redirect(url_for('manage_categories'))
    
    if category.expenses:
        flash('Cannot delete category with existing expenses!', 'danger')
        return redirect(url_for('manage_categories'))
    
    if category.budget:
        db.session.delete(category.budget)
    
    db.session.delete(category)
    db.session.commit()
    
    flash('Category deleted successfully!', 'success')
    return redirect(url_for('manage_categories'))

@app.route('/reports')
def view_reports():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    pie_img = generate_category_pie(user_id)
    comparison_img = generate_monthly_comparison(user_id)
    
    return render_template('reports.html',
                         pie_img=pie_img,
                         comparison_img=comparison_img)

def generate_category_pie(user_id):
    categories = Category.query.filter_by(user_id=user_id).all()
    category_data = []
    labels = []
    colors = plt.cm.tab20.colors
    
    for i, category in enumerate(categories):
        total = sum(exp.amount for exp in category.expenses)
        if total > 0:
            category_data.append(total)
            labels.append(category.name)
    
    if category_data:
        fig, ax = plt.subplots(figsize=(8, 8))
        ax.pie(category_data, 
              labels=labels, 
              autopct='%1.1f%%',
              startangle=140,
              colors=colors[:len(category_data)])
        ax.set_title('Category-wise Spending', pad=20)
        
        img = BytesIO()
        plt.savefig(img, format='png', dpi=100, transparent=True)
        img.seek(0)
        plt.close(fig)
        
        return base64.b64encode(img.getvalue()).decode('utf-8')
    return None

def generate_monthly_comparison(user_id):
    expenses = Expense.query.filter_by(user_id=user_id).all()
    
    if expenses:
        dates = [exp.date for exp in expenses]
        amounts = [exp.amount for exp in expenses]
        
        df = pd.DataFrame({'date': dates, 'amount': amounts})
        df['date'] = pd.to_datetime(df['date'])  # Convert to datetime
        df['month'] = df['date'].dt.to_period('M')
        monthly_totals = df.groupby('month')['amount'].sum().reset_index()
        monthly_totals['month'] = monthly_totals['month'].astype(str)
        
        fig, ax = plt.subplots(figsize=(10, 5))
        bars = ax.bar(monthly_totals['month'], 
                     monthly_totals['amount'],
                     color='#4e73df')
        
        for bar in bars:
            height = bar.get_height()
            ax.text(bar.get_x() + bar.get_width()/2., height,
                   f'₹{height:,.2f}',
                   ha='center', va='bottom')
        
        ax.set_title('Monthly Spending Comparison', pad=20)
        ax.set_xlabel('Month')
        ax.set_ylabel('Total Amount (₹)')
        plt.xticks(rotation=45)
        plt.tight_layout()
        
        img = BytesIO()
        plt.savefig(img, format='png', dpi=100, transparent=True)
        img.seek(0)
        plt.close(fig)
        
        return base64.b64encode(img.getvalue()).decode('utf-8')
    return None

@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        
        if not username or not password:
            flash('Username and password are required!', 'danger')
        elif len(username) > 80:
            flash('Username is too long (max 80 characters)!', 'danger')
        else:
            try:
                existing_user = User.query.filter_by(username=username).first()
                if existing_user:
                    flash('Username already exists!', 'danger')
                else:
                    new_user = User(
                        username=username,
                        password=generate_password_hash(password)
                    )
                    
                    db.session.add(new_user)
                    db.session.commit()
                    
                    flash('Registration successful! Please login.', 'success')
                    return redirect(url_for('login'))
            except Exception as e:
                db.session.rollback()
                flash('An error occurred during registration.', 'danger')
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        
        user = User.query.filter_by(username=username).first()
        
        if user and check_password_hash(user.password, password):
            session['user_id'] = user.id
            flash('Login successful!', 'success')
            return redirect(url_for('index'))
        else:
            flash('Invalid username or password!', 'danger')
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))

if __name__ == '__main__':
    app.run(host='0.0.0.0',port=5000)